"""F01 解析接口测试：会话、字段校验、限流、错误映射。全部离线，打桩模型调用。"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app import auth_store, rate_limit
from app.adapters.dashscope import StructuredResult
from app.api import planning
from app.errors import ServiceError
from app.schemas import ParsedFields, ParsedRequirements


def make_user():
    return {
        "session_id": "s-1",
        "user_id": "u-1",
        "username": "alice",
        "created_at": datetime(2026, 12, 3, tzinfo=timezone.utc),
        "last_login_at": None,
    }


@pytest.fixture(autouse=True)
def clear_limits():
    rate_limit.clear_all()
    yield
    rate_limit.clear_all()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    return TestClient(main.app)


def login(client, monkeypatch):
    monkeypatch.setattr(auth_store, "find_session_user", lambda token_hash: make_user())
    client.cookies.set("session", "token")


def stub_parse(monkeypatch, value):
    async def fake(text):
        return StructuredResult(value, ())

    monkeypatch.setattr(planning, "parse_requirements", fake)


def parsed_result(city_code="350200", days=3, people=2, budget_fen=300000, missing=None):
    fields = ParsedFields(city_code=city_code, days=days, people=people, budget_fen=budget_fen)
    return ParsedRequirements(fields=fields, missing_fields=missing or [], conflicts=[])


def test_parse_returns_fields(client, monkeypatch):
    login(client, monkeypatch)
    stub_parse(monkeypatch, parsed_result())
    response = client.post("/api/v1/requirements/parse", json={"text": "两个人去厦门玩三天"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["fields"]["city_code"] == "350200"
    assert data["missing_fields"] == []
    assert data["conflicts"] == []


def test_parse_reports_missing_fields(client, monkeypatch):
    login(client, monkeypatch)
    stub_parse(monkeypatch, parsed_result(budget_fen=None, missing=["budget_fen"]))
    response = client.post("/api/v1/requirements/parse", json={"text": "两个人去厦门玩三天"})
    assert response.status_code == 200
    assert response.json()["data"]["missing_fields"] == ["budget_fen"]


def test_parse_requires_session(client):
    response = client.post("/api/v1/requirements/parse", json={"text": "去厦门玩"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"


def test_parse_rejects_empty_text(client, monkeypatch):
    login(client, monkeypatch)
    response = client.post("/api/v1/requirements/parse", json={"text": ""})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_parse_rejects_overlong_text(client, monkeypatch):
    login(client, monkeypatch)
    response = client.post("/api/v1/requirements/parse", json={"text": "去" * 2001})
    assert response.status_code == 422


def test_parse_rate_limited_after_five_calls(client, monkeypatch):
    login(client, monkeypatch)
    stub_parse(monkeypatch, parsed_result())
    for _ in range(5):
        assert client.post("/api/v1/requirements/parse", json={"text": "去厦门"}).status_code == 200
    blocked = client.post("/api/v1/requirements/parse", json={"text": "去厦门"})
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    assert int(blocked.headers["Retry-After"]) > 0


def test_parse_model_failure_maps_to_502(client, monkeypatch):
    login(client, monkeypatch)

    async def boom(text):
        raise ServiceError("INVALID_MODEL_OUTPUT", "输出不符合 Schema")

    monkeypatch.setattr(planning, "parse_requirements", boom)
    response = client.post("/api/v1/requirements/parse", json={"text": "去厦门"})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "INVALID_MODEL_OUTPUT"
