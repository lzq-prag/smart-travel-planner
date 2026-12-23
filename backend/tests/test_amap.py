"""高德适配器测试：请求参数、同城过滤、缓存与错误映射（全部离线，用 MockTransport）。"""
import asyncio
import json

import httpx
import pytest

from app.adapters.amap import AmapAdapter, city_prefix
from app.config import (APPROVED_BASE_URL, APPROVED_DIMENSIONS, APPROVED_EMBEDDING,
                        APPROVED_LLM, Settings)
from app.errors import ServiceError


@pytest.fixture(autouse=True)
def clear_cache():
    AmapAdapter.clear_cache()
    yield
    AmapAdapter.clear_cache()


@pytest.fixture
def settings():
    return Settings(
        api_key="test-placeholder",
        base_url=APPROVED_BASE_URL,
        llm_model_name=APPROVED_LLM,
        embedding_model_name=APPROVED_EMBEDDING,
        embedding_dimensions=APPROVED_DIMENSIONS,
        embedding_index_version="test-v1",
        amap_api_key="amap-placeholder",
    )


def amap_response(pois, status="1"):
    return {"status": status, "count": str(len(pois)), "pois": pois}


def poi(poi_id, adcode, location, name="测试地点"):
    return {"id": poi_id, "name": name, "address": "地址", "location": location, "adcode": adcode}


def test_city_prefix_rule():
    assert city_prefix("350500") == "3505"
    assert city_prefix("110000") == "11"
    assert city_prefix("532900") == "5329"


def test_photos_are_parsed_filtered_and_cached(settings):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"status": "1", "pois": [{
            "id": "p1",
            "photos": [
                {"title": "门面", "url": "https://img.example/a.jpg"},
                {"title": "坏图", "url": "not-a-url"},
                {"title": "", "url": "https://img.example/b.jpg"},
            ],
        }]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = AmapAdapter(settings, client)
            return await adapter.photos("p1", limit=5), await adapter.photos("p1", limit=5)

    first, second = asyncio.run(run())
    assert [item["url"] for item in first] == ["https://img.example/a.jpg", "https://img.example/b.jpg"]
    assert second == first
    assert len(calls) == 1, "同一 POI 的图片必须命中缓存"


def test_photos_empty_when_provider_has_none(settings):
    def handler(request):
        return httpx.Response(200, json={"status": "1", "pois": [{"id": "p1"}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AmapAdapter(settings, client).photos("p1")

    assert asyncio.run(run()) == []


def test_request_is_city_limited_and_mapped(settings):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=amap_response([poi("p1", "350502", "118.58,24.90", "开元寺")]))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AmapAdapter(settings, client).search_places("350500", "景点")

    places = asyncio.run(run())
    params = requests[0].url.params
    assert params["citylimit"] == "true" and params["city"] == "350500"
    assert params["key"] == "amap-placeholder"
    assert places[0].poi_id == "p1" and places[0].name == "开元寺"
    assert places[0].lng == 118.58 and places[0].lat == 24.90
    assert places[0].city_code == "350500"


def test_cross_city_and_bad_location_are_dropped(settings):
    def handler(request):
        return httpx.Response(200, json=amap_response([
            poi("p1", "350502", "118.58,24.90"),   # 泉州，保留
            poi("p2", "110105", "116.40,39.90"),   # 北京，丢弃
            poi("p3", "350502", ""),               # 无坐标，丢弃
            poi("p4", "350502", "999,999"),        # 坐标越界，丢弃
        ]))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AmapAdapter(settings, client).search_places("350500", "景点")

    places = asyncio.run(run())
    assert [p.poi_id for p in places] == ["p1"]


def test_duplicate_poi_ids_are_collapsed(settings):
    def handler(request):
        return httpx.Response(200, json=amap_response([
            poi("p1", "350502", "118.58,24.90"),
            poi("p1", "350502", "118.58,24.90"),
        ]))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AmapAdapter(settings, client).search_places("350500", "景点")

    assert len(asyncio.run(run())) == 1


def test_cache_avoids_second_request(settings):
    AmapAdapter.clear_cache()
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=amap_response([poi("p1", "350502", "118.58,24.90")]))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = AmapAdapter(settings, client)
            first = await adapter.search_places("350500", "景点")
            second = await adapter.search_places("350500", "景点")
            return first, second

    first, second = asyncio.run(run())
    assert len(calls) == 1, "缓存应避免重复计费"
    assert first == second


def test_failed_status_maps_to_map_unavailable(settings):
    def handler(request):
        return httpx.Response(200, json={"status": "0", "info": "INVALID_USER_KEY"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await AmapAdapter(settings, client).search_places("350500", "景点")

    with pytest.raises(ServiceError) as error:
        asyncio.run(run())
    assert error.value.code == "MAP_UNAVAILABLE"
    assert "INVALID_USER_KEY" not in str(error.value)


def test_network_error_maps_to_dependency_unavailable(settings):
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await AmapAdapter(settings, client).search_places("350500", "景点")

    with pytest.raises(ServiceError) as error:
        asyncio.run(run())
    assert error.value.code == "DEPENDENCY_UNAVAILABLE"


def test_cityname_fallback_when_adcode_missing(settings):
    """真实接口（extensions=base）常常不返回 adcode，必须退化为城市名校验。"""

    def handler(request):
        return httpx.Response(200, json=amap_response([
            {"id": "q1", "name": "泉州古城", "address": "鲤城区", "location": "118.59,24.91",
             "cityname": "泉州市"},
            {"id": "b1", "name": "故宫", "address": "东城区", "location": "116.40,39.92",
             "cityname": "北京市"},
        ]))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AmapAdapter(settings, client).search_places(
                "350500", "景点", city_name="泉州市"
            )

    places = asyncio.run(run())
    assert [p.poi_id for p in places] == ["q1"]


def test_cityname_fallback_rejects_when_no_name_given(settings):
    def handler(request):
        return httpx.Response(200, json=amap_response([
            {"id": "q1", "name": "泉州古城", "address": "鲤城区", "location": "118.59,24.91",
             "cityname": "泉州市"},
        ]))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AmapAdapter(settings, client).search_places("350500", "景点")

    assert asyncio.run(run()) == []
