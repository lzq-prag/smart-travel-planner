"""骨架接口测试：/health、request_id、统一错误响应。不访问网络与数据库。"""
import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.errors import ServiceError


@pytest.fixture
def client():
    return TestClient(main.app)


def patch_database(monkeypatch, ok: bool):
    async def fake_check(timeout: float = 3.0) -> bool:
        return ok

    monkeypatch.setattr(main, "check_database", fake_check)


def patch_secrets(monkeypatch, present: bool):
    monkeypatch.setattr(main, "_secret_present", lambda name: present)


def test_health_ok_when_database_and_keys_ready(client, monkeypatch):
    patch_database(monkeypatch, True)
    patch_secrets(monkeypatch, True)
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "dependencies": {"database": "ok", "model": "ok", "map": "ok"},
    }


def test_health_503_when_database_down(client, monkeypatch):
    patch_database(monkeypatch, False)
    patch_secrets(monkeypatch, True)
    response = client.get("/api/v1/health")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["dependencies"]["database"] == "down"


def test_health_degraded_without_keys(client, monkeypatch):
    patch_database(monkeypatch, True)
    patch_secrets(monkeypatch, False)
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["dependencies"]["model"] == "unconfigured"
    assert body["dependencies"]["map"] == "unconfigured"


def test_every_response_carries_request_id(client, monkeypatch):
    patch_database(monkeypatch, True)
    patch_secrets(monkeypatch, True)
    response = client.get("/api/v1/health")
    assert response.headers.get("X-Request-ID")
    assert len(response.headers["X-Request-ID"]) == 16


def test_unknown_route_uses_error_envelope(client):
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert body["request_id"] == response.headers["X-Request-ID"]


def test_validation_error_uses_envelope(monkeypatch):
    app = main.create_app()

    @app.get("/api/v1/_echo")
    async def echo(n: int):
        return {"n": n}

    client = TestClient(app)
    response = client.get("/api/v1/_echo", params={"n": "abc"})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["details"]["fields"][0]["loc"][-1] == "n"
    assert "abc" not in response.text  # 不回显原始输入


def test_service_error_maps_status_from_appendix(client, monkeypatch):
    app = main.create_app()

    @app.get("/api/v1/_conflict")
    async def conflict():
        raise ServiceError("VERSION_CONFLICT", "版本已变化")

    @app.get("/api/v1/_rate")
    async def rate():
        raise ServiceError("RATE_LIMITED", "太频繁")

    with TestClient(app) as c:
        first = c.get("/api/v1/_conflict")
        second = c.get("/api/v1/_rate")
    assert first.status_code == 409
    assert first.json()["error"]["code"] == "VERSION_CONFLICT"
    assert second.status_code == 429
