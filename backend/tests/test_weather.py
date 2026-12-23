"""F11 天气接口测试：适配器解析/缓存/错误映射，以及路由鉴权与 404。全部离线。"""
import asyncio
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main
from app import auth_store
from app.adapters.amap import AmapAdapter
from app.api import catalog
from app.config import (APPROVED_BASE_URL, APPROVED_DIMENSIONS, APPROVED_EMBEDDING,
                        APPROVED_LLM, Settings)
from app.errors import ServiceError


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


def weather_payload(days=2):
    casts = [
        {"date": f"2026-12-0{index + 3}", "dayweather": "多云", "nightweather": "阴",
         "daytemp": str(25 - index), "nighttemp": str(19 - index), "daywind": "北", "daypower": "1-3"}
        for index in range(days)
    ]
    return {"status": "1", "count": "1",
            "forecasts": [{"city": "福州市", "adcode": "350100", "reporttime": "2026-12-03 20:00:00",
                           "casts": casts}]}


def test_forecast_parses_temperatures(settings):
    def handler(request):
        assert "weatherInfo" in str(request.url)
        assert request.url.params["extensions"] == "all"
        return httpx.Response(200, json=weather_payload())

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AmapAdapter(settings, client).forecast("350100")

    data = asyncio.run(run())
    assert data["city_name"] == "福州市"
    assert len(data["days"]) == 2
    assert data["days"][0]["day_temp_c"] == 25
    assert isinstance(data["days"][0]["day_temp_c"], int)


def test_forecast_is_cached(settings):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=weather_payload())

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = AmapAdapter(settings, client)
            first = await adapter.forecast("350100")
            second = await adapter.forecast("350100")
            return first, second

    first, second = asyncio.run(run())
    assert len(calls) == 1, "天气应走缓存，避免重复计费"
    assert first == second


def test_forecast_without_days_maps_to_map_unavailable(settings):
    def handler(request):
        return httpx.Response(200, json={"status": "1", "forecasts": []})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await AmapAdapter(settings, client).forecast("350100")

    with pytest.raises(ServiceError) as error:
        asyncio.run(run())
    assert error.value.code == "MAP_UNAVAILABLE"


def make_user():
    return {"session_id": "s-1", "user_id": "u-1", "username": "alice",
            "created_at": datetime(2026, 12, 3, tzinfo=timezone.utc), "last_login_at": None}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    return TestClient(main.app)


def login(client, monkeypatch):
    monkeypatch.setattr(auth_store, "find_session_user", lambda token_hash: make_user())
    client.cookies.set("session", "token")


def test_weather_requires_session(client):
    response = client.get("/api/v1/cities/350100/weather")
    assert response.status_code == 401


def test_weather_returns_forecast(client, monkeypatch):
    login(client, monkeypatch)

    async def fake(code):
        assert code == "350100"
        return {"city_code": "350100", "city_name": "福州市", "reporttime": "2026-12-03 20:00:00",
                "days": [{"date": "2026-12-03", "day_weather": "多云", "night_weather": "阴",
                          "day_temp_c": 25, "night_temp_c": 19, "day_wind": "北", "day_power": "1-3"}]}

    monkeypatch.setattr(catalog, "fetch_forecast", fake)
    response = client.get("/api/v1/cities/350100/weather")
    assert response.status_code == 200
    assert response.json()["data"]["days"][0]["day_temp_c"] == 25


def test_weather_404_for_unknown_city(client, monkeypatch):
    login(client, monkeypatch)

    async def fake(code):
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")

    monkeypatch.setattr(catalog, "fetch_forecast", fake)
    response = client.get("/api/v1/cities/999999/weather")
    assert response.status_code == 404
