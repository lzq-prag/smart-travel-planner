"""F12 路线测试：适配器解析/缓存/错误、服务编排、接口形状与降级。全部离线。"""
import asyncio
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main
from app import auth_store, itinerary_store
from app.adapters.amap import AmapAdapter
from app.api import routes as routes_api
from app.config import (APPROVED_BASE_URL, APPROVED_DIMENSIONS, APPROVED_EMBEDDING,
                        APPROVED_LLM, Settings)
from app.errors import ServiceError
from app.services import routes as routes_service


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


@pytest.fixture(autouse=True)
def clear_cache():
    AmapAdapter.clear_cache()
    yield
    AmapAdapter.clear_cache()


def route_payload(distance="9353", duration="1726"):
    return {"status": "1", "count": "1",
            "route": {"paths": [{"distance": distance, "duration": duration, "steps": [{}]}]}}


def test_direction_parses_distance_and_duration(settings):
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["params"] = request.url.params
        return httpx.Response(200, json=route_payload())

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AmapAdapter(settings, client).direction(
                "driving", "118.096000,24.479000", "118.106000,24.445000"
            )

    data = asyncio.run(run())
    assert "/direction/driving" in seen["path"]
    assert seen["params"]["origin"] == "118.096000,24.479000"
    assert data["distance_m"] == 9353 and data["duration_s"] == 1726


def test_direction_is_cached(settings):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=route_payload())

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = AmapAdapter(settings, client)
            first = await adapter.direction("walking", "a", "b")
            second = await adapter.direction("walking", "a", "b")
            return first, second

    first, second = asyncio.run(run())
    assert len(calls) == 1
    assert first == second


def test_direction_rejects_unsupported_mode(settings):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
            await AmapAdapter(settings, client).direction("transit", "a", "b")

    with pytest.raises(ServiceError) as error:
        asyncio.run(run())
    assert error.value.code == "VALIDATION_ERROR"


def test_direction_without_paths_maps_to_map_unavailable(settings):
    def handler(request):
        return httpx.Response(200, json={"status": "1", "route": {"paths": []}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await AmapAdapter(settings, client).direction("driving", "a", "b")

    with pytest.raises(ServiceError) as error:
        asyncio.run(run())
    assert error.value.code == "MAP_UNAVAILABLE"


def revision_days():
    return {
        "id": "rev-1",
        "days": [
            {
                "day_index": 1,
                "activities": [
                    {"id": "a1", "title": "鼓浪屿", "place": {"lng": 118.06, "lat": 24.44}},
                    {"id": "a2", "title": "午餐", "place": {"lng": 118.07, "lat": 24.45}},
                    {"id": "a3", "title": "自由活动", "place": None},
                ],
            },
            {"day_index": 2, "activities": [{"id": "b1", "title": "南普陀", "place": {"lng": 118.09, "lat": 24.44}}]},
        ],
    }


def test_build_routes_skips_unlocated_and_counts_failures(monkeypatch, settings):
    monkeypatch.setattr(routes_service, "load_settings", lambda: settings)
    monkeypatch.setattr(itinerary_store, "get_revision", lambda owner, iid, rid: revision_days())

    calls = {"n": 0}

    async def fake_direction(self, mode, origin, destination):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"mode": mode, "origin": origin, "destination": destination,
                    "distance_m": 9353, "duration_s": 1726}
        raise ServiceError("MAP_UNAVAILABLE", "boom")

    monkeypatch.setattr(AmapAdapter, "direction", fake_direction)

    async def run():
        return await routes_service.build_routes("u1", "i1", "rev-1", "driving")

    data = asyncio.run(run())
    # 第 1 天有 2 个有坐标的点 → 1 段；第 2 天只有 1 个点 → 0 段
    assert data["days"][0]["legs"][0]["distance_m"] == 9353
    assert data["days"][1]["legs"] == []
    assert data["unresolved_legs"] == 0


def test_build_routes_reports_unresolved(monkeypatch, settings):
    monkeypatch.setattr(routes_service, "load_settings", lambda: settings)
    monkeypatch.setattr(itinerary_store, "get_revision", lambda owner, iid, rid: revision_days())

    async def always_fail(self, mode, origin, destination):
        raise ServiceError("MAP_UNAVAILABLE", "boom")

    monkeypatch.setattr(AmapAdapter, "direction", always_fail)

    async def run():
        return await routes_service.build_routes("u1", "i1", "rev-1", "walking")

    data = asyncio.run(run())
    assert data["unresolved_legs"] == 1
    assert data["days"][0]["legs"] == []


def test_build_routes_rejects_bad_mode():
    async def run():
        await routes_service.build_routes("u1", "i1", "rev-1", "transit")

    with pytest.raises(ServiceError) as error:
        asyncio.run(run())
    assert error.value.code == "VALIDATION_ERROR"


def make_user():
    return {"session_id": "s-1", "user_id": "u-1", "username": "alice",
            "created_at": datetime(2026, 12, 12, tzinfo=timezone.utc), "last_login_at": None}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    return TestClient(main.app)


def login(client, monkeypatch):
    monkeypatch.setattr(auth_store, "find_session_user", lambda token_hash: make_user())
    client.cookies.set("session", "token")


ITINERARY = "11111111-1111-1111-1111-111111111111"
REVISION = "22222222-2222-2222-2222-222222222222"


def test_routes_endpoint_shape(client, monkeypatch):
    login(client, monkeypatch)

    async def fake(owner, iid, rid, mode):
        return {"revision_id": rid, "mode": mode, "unresolved_legs": 0,
                "days": [{"day_index": 1, "legs": [{
                    "from_activity_id": "a1", "to_activity_id": "a2",
                    "from_title": "鼓浪屿", "to_title": "午餐",
                    "distance_m": 1200, "duration_s": 900}]}]}

    monkeypatch.setattr(routes_api, "build_routes", fake)
    response = client.get(f"/api/v1/itineraries/{ITINERARY}/revisions/{REVISION}/routes")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["days"][0]["legs"][0]["distance_m"] == 1200


def test_routes_endpoint_warns_when_partial(client, monkeypatch):
    login(client, monkeypatch)

    async def fake(owner, iid, rid, mode):
        return {"revision_id": rid, "mode": mode, "unresolved_legs": 2, "days": []}

    monkeypatch.setattr(routes_api, "build_routes", fake)
    response = client.get(f"/api/v1/itineraries/{ITINERARY}/revisions/{REVISION}/routes")
    assert response.status_code == 200
    warnings = response.json()["warnings"]
    assert warnings and warnings[0]["code"] == "ROUTE_PARTIAL"


def test_routes_endpoint_rejects_bad_mode(client, monkeypatch):
    login(client, monkeypatch)
    response = client.get(f"/api/v1/itineraries/{ITINERARY}/revisions/{REVISION}/routes?mode=transit")
    assert response.status_code == 422


def test_routes_endpoint_404(client, monkeypatch):
    login(client, monkeypatch)

    async def fake(owner, iid, rid, mode):
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")

    monkeypatch.setattr(routes_api, "build_routes", fake)
    response = client.get(f"/api/v1/itineraries/{ITINERARY}/revisions/{REVISION}/routes")
    assert response.status_code == 404
