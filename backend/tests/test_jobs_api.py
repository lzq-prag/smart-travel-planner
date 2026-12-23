"""任务接口测试：generate（202 / CSRF / 幂等头 / 冲突）、jobs 查询与取消。全部打桩。"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app import auth_store, job_store

SECRET = "test-secret"
SESSION_TOKEN = "session-token"
REQUEST = {
    "city_code": "350200", "start_date": None, "days": 2, "people": 2, "budget_fen": 300000,
    "currency": "CNY", "excluded_costs": ["intercity_transport"], "preferences": [],
    "pace": "normal", "notes": "",
}


def make_user():
    return {
        "session_id": "s-1",
        "user_id": "u-1",
        "username": "alice",
        "created_at": datetime(2026, 12, 3, tzinfo=timezone.utc),
        "last_login_at": None,
    }


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    return TestClient(main.app, headers={"Origin": "http://testserver"})


def login(client, monkeypatch):
    monkeypatch.setattr(auth_store, "find_session_user", lambda token_hash: make_user())
    client.cookies.set("session", SESSION_TOKEN)


def csrf_headers(client):
    token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token, "Idempotency-Key": "key-000123"}


def test_generate_returns_202(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(job_store, "enqueue", lambda *a, **k: {"job_id": "j-1", "reused": False, "status": "queued"})
    response = client.post("/api/v1/itineraries/generate", json={"request": REQUEST}, headers=csrf_headers(client))
    assert response.status_code == 202
    assert response.json()["data"]["job_id"] == "j-1"


def test_generate_requires_csrf(client, monkeypatch):
    login(client, monkeypatch)
    response = client.post(
        "/api/v1/itineraries/generate",
        json={"request": REQUEST},
        headers={"Idempotency-Key": "key-000123"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_REJECTED"


def test_generate_requires_idempotency_key(client, monkeypatch):
    login(client, monkeypatch)
    response = client.post(
        "/api/v1/itineraries/generate",
        json={"request": REQUEST},
        headers={"X-CSRF-Token": csrf_headers(client)["X-CSRF-Token"]},
    )
    assert response.status_code == 422


def test_generate_conflict_maps_to_409(client, monkeypatch):
    login(client, monkeypatch)

    def boom(*args, **kwargs):
        from app.errors import ServiceError
        raise ServiceError("JOB_ALREADY_RUNNING", "already running")

    monkeypatch.setattr(job_store, "enqueue", boom)
    response = client.post("/api/v1/itineraries/generate", json={"request": REQUEST}, headers=csrf_headers(client))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "JOB_ALREADY_RUNNING"


def test_get_job_shape(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(
        job_store,
        "get_for_owner",
        lambda owner, job_id: {
            "job_id": job_id, "type": "generate", "status": "running", "stage": "generate",
            "progress_hint": "生成行程", "result": None, "error": None,
            "created_at": "2026-12-03T10:00:00+00:00",
        },
    )
    response = client.get("/api/v1/jobs/11111111-1111-1111-1111-111111111111")
    assert response.status_code == 200
    assert response.json()["data"]["stage"] == "generate"


def test_get_job_404_when_not_owner(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(job_store, "get_for_owner", lambda owner, job_id: None)
    response = client.get("/api/v1/jobs/11111111-1111-1111-1111-111111111111")
    assert response.status_code == 404


def test_cancel_job_returns_204(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(job_store, "cancel", lambda owner, job_id: "cancelled")
    response = client.post("/api/v1/jobs/11111111-1111-1111-1111-111111111111/cancel", headers=csrf_headers(client))
    assert response.status_code == 204


def test_cancel_finished_job_returns_409(client, monkeypatch):
    login(client, monkeypatch)

    def boom(owner, job_id):
        from app.errors import ServiceError
        raise ServiceError("VERSION_CONFLICT", "Job already finished")

    monkeypatch.setattr(job_store, "cancel", boom)
    response = client.post("/api/v1/jobs/11111111-1111-1111-1111-111111111111/cancel", headers=csrf_headers(client))
    assert response.status_code == 409
