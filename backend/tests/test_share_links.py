"""只读分享的真实 PostgreSQL 规则、API 权限及日志脱敏测试。"""
import asyncio
import json
import logging
import uuid
from datetime import date, datetime, time, timedelta
from urllib.parse import unquote

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Json

import app.main as main
from app import auth_store, revision_store, security, share_store
from app.api import share_links
from app.db import check_database, database_url
from app.errors import ServiceError
from app.observability import ShareAccessLogFilter, redact_path
from app.schemas import Activity, Plan, TripRequest
from app.services.generation import _persist


def _db_available() -> bool:
    try:
        return asyncio.run(check_database())
    except Exception:
        return False


requires_db = pytest.mark.skipif(not _db_available(), reason="PostgreSQL 不可用")
REQUEST = TripRequest(city_code="350200", start_date=date(2027, 1, 2), days=1, people=2, budget_fen=100000)


def _create_itinerary(owner):
    plan = Plan(activities=[Activity(activity_key="a1", day_index=1, order_index=1, kind="free",
                                     title="测试海边散步", start_time=time(9), end_time=time(10),
                                     duration_min=60, evidence_ids=[], transport_note="步行")],
                budget_items=[], warnings=["测试提示"])
    ids = _persist(REQUEST, owner, "厦门市", plan, {})
    revision_store.confirm_revision(owner, ids["itinerary_id"], ids["revision_id"], None)
    return ids


@pytest.fixture
def env():
    usernames = []
    try:
        users = []
        for _ in range(2):
            username = f"share_{uuid.uuid4().hex[:8]}"
            user = auth_store.create_user(username, security.hash_password("demo-password-1"))
            usernames.append(username)
            users.append(str(user["id"]))
        ids = _create_itinerary(users[0])
        other = _create_itinerary(users[1])
        candidate = uuid.uuid4()
        with psycopg.connect(database_url()) as conn:
            conn.execute("""insert into revisions (id, itinerary_id, revision_no, status, request_snapshot, total_fen)
                            values (%s, %s, 2, 'candidate', %s, 0)""",
                         (candidate, ids["itinerary_id"], Json(REQUEST.model_dump(mode="json"))))
        yield {"owner": users[0], "other": users[1], "username": usernames[0], **ids,
               "other_revision": other["revision_id"], "candidate": str(candidate)}
    finally:
        for username in usernames:
            auth_store.delete_user(username)


def create(env):
    return share_store.create_share(env["owner"], env["itinerary_id"], env["revision_id"])


def token_of(share):
    return share["path"].removeprefix("/shared/")


@requires_db
def test_create_confirmed_share_and_read_exact_revision(env):
    share = create(env)
    assert set(share) == {"share_id", "path", "expires_at"}
    assert share["path"].startswith("/shared/") and share_store.TOKEN_PATTERN.fullmatch(token_of(share))
    # 两个时间戳都使用数据库时钟，避免 Windows 与 PostgreSQL 时间精度差异。
    record = share_store.list_shares(env["owner"], env["itinerary_id"])[0]
    assert record["share_id"] == share["share_id"]
    assert datetime.fromisoformat(share["expires_at"]) - datetime.fromisoformat(record["created_at"]) == timedelta(days=7)
    view = share_store.get_shared(token_of(share))
    assert view["id"] == env["revision_id"] and view["revision_no"] == 1
    assert view["days"][0]["activities"][0]["title"] == "测试海边散步"
    assert "budget" in view and view["warnings"] == ["测试提示"]
    assert not {"owner_user_id", "user_id", "username", "email", "itinerary_id"} & view.keys()
    listed = share_store.list_shares(env["owner"], env["itinerary_id"])
    assert listed[0]["status"] == "active" and listed[0]["path"] == share["path"]
    assert share_store.list_shares(env["other"], env["itinerary_id"]) is None


@requires_db
@pytest.mark.parametrize("scenario,code", [("candidate", "VALIDATION_ERROR"),
                                             ("non_owner", "RESOURCE_NOT_FOUND"),
                                             ("different_itinerary", "RESOURCE_NOT_FOUND")])
def test_share_creation_rejects_wrong_owner_or_revision(env, scenario, code):
    owner = env["other"] if scenario == "non_owner" else env["owner"]
    revision = env["candidate"] if scenario == "candidate" else env["other_revision"] if scenario == "different_itinerary" else env["revision_id"]
    with pytest.raises(ServiceError) as error:
        share_store.create_share(owner, env["itinerary_id"], revision)
    assert error.value.code == code


@requires_db
def test_expired_share_is_hidden_and_not_reusable(env):
    share = create(env)
    with psycopg.connect(database_url()) as conn:
        conn.execute("update share_links set expires_at = now() - interval '1 minute' where id = %s", (share["share_id"],))
    assert share_store.get_shared(token_of(share)) is None
    item = share_store.list_shares(env["owner"], env["itinerary_id"])[0]
    assert item["status"] == "expired" and item["path"] is None
    assert share_store.revoke_share(env["owner"], share["share_id"]) is True
    item = share_store.list_shares(env["owner"], env["itinerary_id"])[0]
    assert item["status"] == "revoked" and item["path"] is None


@requires_db
def test_revoke_is_idempotent_owner_only_and_keeps_other_links(env):
    first, second = create(env), create(env)
    assert first["path"] != second["path"]
    assert share_store.revoke_share(env["other"], first["share_id"]) is False
    assert share_store.get_shared(token_of(first)) is not None
    assert share_store.revoke_share(env["owner"], first["share_id"]) is True
    assert share_store.revoke_share(env["owner"], first["share_id"]) is True
    assert share_store.get_shared(token_of(first)) is None
    assert share_store.get_shared(token_of(second)) is not None
    items = share_store.list_shares(env["owner"], env["itinerary_id"])
    assert [(item["status"], item["path"]) for item in items] == [("active", second["path"]), ("revoked", None)]


@requires_db
def test_share_invalid_after_itinerary_soft_delete(env):
    share = create(env)
    with psycopg.connect(database_url()) as conn:
        conn.execute("update itineraries set deleted_at = now() where id = %s", (env["itinerary_id"],))
    assert share_store.get_shared(token_of(share)) is None
    assert share_store.list_shares(env["owner"], env["itinerary_id"]) is None
    with pytest.raises(ServiceError) as error:
        create(env)
    assert error.value.code == "RESOURCE_NOT_FOUND"


@requires_db
def test_share_list_only_most_recent_twenty(env):
    records = [create(env) for _ in range(21)]
    listed = share_store.list_shares(env["owner"], env["itinerary_id"])
    assert len(listed) == 20
    assert [row["share_id"] for row in listed] == [row["share_id"] for row in reversed(records[1:])]


@pytest.mark.parametrize("token", ["short", "a" * 31, "a" * 65, "!" * 43, "a" * 32 + "\n"])
def test_bad_token_never_queries_database(monkeypatch, token):
    monkeypatch.setattr(share_store, "_connect", lambda: pytest.fail("Unexpected database query"))
    assert share_store.get_shared(token) is None


def test_public_missing_token_returns_404_without_cookie(monkeypatch):
    monkeypatch.setattr(share_store, "_connect", lambda: pytest.fail("Unexpected database query"))
    with TestClient(main.app) as client:
        response = client.get("/api/v1/shared/invalid")
    assert response.status_code == 404 and response.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert response.headers["Cache-Control"] == "no-store"


def test_redact_path_and_access_log():
    token = "abcdef0123456789abcdef0123456789"
    target = f"/api/v1/shared/{token}"
    assert redact_path(target) == "/api/v1/shared/{token}"
    assert redact_path("/api/v1/shares/123") == "/api/v1/shares/{share_id}"
    assert redact_path("/api/v1/itineraries/x") == "/api/v1/itineraries/x"
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:1", "GET", target + "?anything=1", "1.1", 200), None)
    assert ShareAccessLogFilter().filter(record)
    assert token not in record.getMessage() and "/api/v1/shared/{token}" in record.getMessage()


@requires_db
def test_real_share_api_auth_public_access_revoke_and_log_privacy(env, monkeypatch):
    events = []
    capture = lambda event, **fields: events.append({"event": event, **fields})
    monkeypatch.setattr(main, "log_event", capture)
    monkeypatch.setattr(share_links, "log_event", capture)
    path = f"/api/v1/itineraries/{env['itinerary_id']}/shares"
    with TestClient(main.app, headers={"Origin": "http://testserver"}) as owner, TestClient(main.app) as guest:
        assert guest.get(path).status_code == 401
        csrf = owner.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
        login = owner.post("/api/v1/auth/login", json={"username": env["username"], "password": "demo-password-1"},
                           headers={"X-CSRF-Token": csrf})
        assert login.status_code == 200
        csrf = owner.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
        body = {"revision_id": env["revision_id"]}
        assert owner.post(path, json=body).status_code == 403
        created = owner.post(path, json=body, headers={"X-CSRF-Token": csrf})
        assert created.status_code == 201
        data = created.json()["data"]
        token = token_of(data)
        url = "/api/v1" + data["path"]
        response = guest.get(url)
        assert response.status_code == 200 and response.json()["data"]["days"]
        assert response.json()["data"] == share_store.get_shared(token)
        assert response.headers["X-Share-Expires-At"] == data["expires_at"]
        assert unquote(response.headers["X-Share-City-Name"]) == "厦门市"
        assert response.headers["Cache-Control"] == "no-store"
        assert owner.get(path).json()["data"][0]["status"] == "active"
        revoke_url = f"/api/v1/shares/{data['share_id']}"
        assert owner.delete(revoke_url).status_code == 403
        assert owner.delete(revoke_url, headers={"X-CSRF-Token": csrf}).status_code == 204
        assert owner.delete(revoke_url, headers={"X-CSRF-Token": csrf}).status_code == 204
        failed = guest.get(url)
        assert failed.status_code == 404 and failed.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
        assert owner.get(path).json()["data"][0]["path"] is None
    captured = json.dumps(events)
    assert token not in captured and data["share_id"] not in captured
    assert any(event.get("path") == "/api/v1/shared/{token}" and event.get("status") == 200 for event in events)
    assert any(event.get("path") == "/api/v1/shared/{token}" and event.get("status") == 404 for event in events)
