"""C/D 档接口测试：编辑任务、确认、放弃、删除、导出与下载。全部打桩，不连库不调模型。"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app import auth_store, job_store, revision_store
from app.api import exports as exports_api
from app.api import itineraries
from app.errors import ServiceError

SECRET = "test-secret"
SESSION_TOKEN = "session-token"
ITINERARY = "11111111-1111-1111-1111-111111111111"
REVISION = "22222222-2222-2222-2222-222222222222"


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


def headers(client, extra: dict | None = None) -> dict:
    token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
    base = {"X-CSRF-Token": token, "Idempotency-Key": "key-000123"}
    base.update(extra or {})
    return base


EDIT_BODY = {"base_revision_id": REVISION, "instruction": "第二天改成室内活动", "scope": {"day_index": 2}}


def test_edit_returns_202(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(revision_store, "check_edit_scope", lambda *a, **k: itineraries.TripRequest(
        city_code="350200", days=2, people=2, budget_fen=300000))
    monkeypatch.setattr(itineraries, "fetch_cities", lambda: [("350200", "厦门市", True, True)])
    monkeypatch.setattr(job_store, "enqueue", lambda *a, **k: {"job_id": "j-1", "reused": False, "status": "queued"})
    response = client.post(f"/api/v1/itineraries/{ITINERARY}/edits", json=EDIT_BODY, headers=headers(client))
    assert response.status_code == 202 and response.json()["data"]["job_id"] == "j-1"


def test_edit_requires_csrf(client, monkeypatch):
    login(client, monkeypatch)
    response = client.post(
        f"/api/v1/itineraries/{ITINERARY}/edits", json=EDIT_BODY, headers={"Idempotency-Key": "key-000123"}
    )
    assert response.status_code == 403


def test_edit_detects_destination_change_before_enqueuing(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(revision_store, "check_edit_scope", lambda *args: itineraries.TripRequest(
        city_code="350200", days=2, people=2, budget_fen=300000))
    monkeypatch.setattr(itineraries, "fetch_cities", lambda: [("350100", "福州市", True, True)])
    response = client.post(f"/api/v1/itineraries/{ITINERARY}/edits",
                           json={**EDIT_BODY, "instruction": "改去福州玩"}, headers=headers(client))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REPLAN_REQUIRED"


def test_edit_rejects_out_of_range_day(client, monkeypatch):
    login(client, monkeypatch)

    def boom(*args, **kwargs):
        raise ServiceError("VALIDATION_ERROR", "day_index out of range")

    monkeypatch.setattr(revision_store, "check_edit_scope", boom)
    response = client.post(f"/api/v1/itineraries/{ITINERARY}/edits", json=EDIT_BODY, headers=headers(client))
    assert response.status_code == 422


def test_edit_404_when_not_owner(client, monkeypatch):
    login(client, monkeypatch)

    def boom(*args, **kwargs):
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")

    monkeypatch.setattr(revision_store, "check_edit_scope", boom)
    response = client.post(f"/api/v1/itineraries/{ITINERARY}/edits", json=EDIT_BODY, headers=headers(client))
    assert response.status_code == 404


def test_confirm_switches_current(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(revision_store, "confirm_revision", lambda *a, **k: REVISION)
    response = client.post(
        f"/api/v1/itineraries/{ITINERARY}/revisions/{REVISION}/confirm",
        json={"expected_current_revision_id": None},
        headers=headers(client),
    )
    assert response.status_code == 200
    assert response.json()["data"]["current_revision_id"] == REVISION


def test_confirm_conflict(client, monkeypatch):
    login(client, monkeypatch)

    def boom(*args, **kwargs):
        raise ServiceError("VERSION_CONFLICT", "Current revision changed")

    monkeypatch.setattr(revision_store, "confirm_revision", boom)
    response = client.post(
        f"/api/v1/itineraries/{ITINERARY}/revisions/{REVISION}/confirm",
        json={"expected_current_revision_id": None},
        headers=headers(client),
    )
    assert response.status_code == 409


def test_discard_candidate_204(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(revision_store, "delete_revision_candidate", lambda *a, **k: "deleted")
    response = client.delete(f"/api/v1/itineraries/{ITINERARY}/revisions/{REVISION}", headers=headers(client))
    assert response.status_code == 204


def test_discard_confirmed_revision_conflicts(client, monkeypatch):
    login(client, monkeypatch)

    def boom(*args, **kwargs):
        raise ServiceError("VERSION_CONFLICT", "Confirmed revision cannot be discarded")

    monkeypatch.setattr(revision_store, "delete_revision_candidate", boom)
    response = client.delete(f"/api/v1/itineraries/{ITINERARY}/revisions/{REVISION}", headers=headers(client))
    assert response.status_code == 409


def test_delete_itinerary_204(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(revision_store, "soft_delete_itinerary", lambda *a, **k: True)
    assert client.delete(f"/api/v1/itineraries/{ITINERARY}", headers=headers(client)).status_code == 204


def test_delete_itinerary_404(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(revision_store, "soft_delete_itinerary", lambda *a, **k: False)
    assert client.delete(f"/api/v1/itineraries/{ITINERARY}", headers=headers(client)).status_code == 404


def test_export_markdown_accepted(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(revision_store, "enqueue_export", lambda *a, **k: "j-2")
    response = client.post(
        f"/api/v1/itineraries/{ITINERARY}/exports",
        json={"revision_id": REVISION, "format": "markdown"},
        headers=headers(client),
    )
    assert response.status_code == 202 and response.json()["data"]["job_id"] == "j-2"


def test_export_pdf_accepted(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(revision_store, "enqueue_export", lambda *a, **k: "j-3")
    response = client.post(
        f"/api/v1/itineraries/{ITINERARY}/exports",
        json={"revision_id": REVISION, "format": "pdf"},
        headers=headers(client),
    )
    assert response.status_code == 202 and response.json()["data"]["job_id"] == "j-3"


def test_list_exports_shape(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(
        revision_store,
        "list_exports",
        lambda *a, **k: [{
            "export_id": "e-1", "revision_id": REVISION, "format": "markdown", "status": "ready",
            "expires_at": "2026-12-10T10:00:00+00:00", "download_url": "/api/v1/exports/e-1/download",
        }],
    )
    response = client.get(f"/api/v1/itineraries/{ITINERARY}/exports")
    assert response.status_code == 200
    assert response.json()["data"][0]["status"] == "ready"


def test_download_not_ready_conflicts(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(revision_store, "get_export_for_download",
                        lambda *a, **k: {"status": "running", "format": "markdown", "storage_key": None})
    response = client.get("/api/v1/exports/33333333-3333-3333-3333-333333333333/download")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EXPORT_NOT_READY"


def test_download_expired_410(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(revision_store, "get_export_for_download",
                        lambda *a, **k: {"status": "expired", "format": "markdown", "storage_key": "x.md"})
    response = client.get("/api/v1/exports/33333333-3333-3333-3333-333333333333/download")
    assert response.status_code == 410
    assert response.json()["error"]["code"] == "EXPORT_EXPIRED"


def test_download_ready_returns_markdown(client, monkeypatch, tmp_path):
    login(client, monkeypatch)
    file = tmp_path / "e.md"
    file.write_text("# 厦门三日\n", encoding="utf-8")
    monkeypatch.setattr(revision_store, "get_export_for_download",
                        lambda *a, **k: {"status": "ready", "format": "markdown", "storage_key": "e.md"})
    monkeypatch.setattr(exports_api, "resolve_path", lambda key: file)
    response = client.get("/api/v1/exports/33333333-3333-3333-3333-333333333333/download")
    assert response.status_code == 200
    assert "markdown" in response.headers["content-type"]
    assert "attachment" in response.headers["content-disposition"]
    assert "# 厦门三日" in response.text


def test_download_ready_returns_pdf(client, monkeypatch, tmp_path):
    login(client, monkeypatch)
    file = tmp_path / "e.pdf"
    file.write_bytes(b"%PDF-1.4\n%%EOF\n")
    monkeypatch.setattr(revision_store, "get_export_for_download",
                        lambda *a, **k: {"status": "ready", "format": "pdf", "storage_key": "e.pdf"})
    monkeypatch.setattr(exports_api, "resolve_path", lambda key: file)
    response = client.get("/api/v1/exports/33333333-3333-3333-3333-333333333333/download")
    assert response.status_code == 200
    assert "application/pdf" in response.headers["content-type"]
    assert response.headers["content-disposition"].endswith(".pdf\"") or ".pdf" in response.headers["content-disposition"]


def test_compare_cleanup_requests_draft_guard(client, monkeypatch):
    from unittest.mock import Mock

    login(client, monkeypatch)
    delete = Mock(return_value=False)
    monkeypatch.setattr(revision_store, "soft_delete_itinerary", delete)
    response = client.delete(f"/api/v1/itineraries/{ITINERARY}?draft_only=true", headers=headers(client))
    assert response.status_code == 404
    assert delete.call_args.kwargs == {"draft_only": True}
