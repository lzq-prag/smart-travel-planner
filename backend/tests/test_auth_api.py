"""F00 账号与会话接口测试：不连数据库，auth_store 全部用桩替换。"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from scripts.http_checks import csrf_headers, post_auth

import app.main as main
from app import auth_store, rate_limit, security
from app.errors import ServiceError

SECRET = "test-session-secret"
SESSION_TOKEN = "session-token-for-tests"
USER_ID = "11111111-1111-1111-1111-111111111111"
CREATED = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    rate_limit.clear_all()
    return TestClient(main.app, headers={"Origin": "http://testserver"})


@pytest.fixture
def fake_store(monkeypatch):
    """把 auth_store 的数据库函数替换为记录调用的桩。"""
    calls = {"create_user": 0, "create_session": 0, "revoke": 0, "revoke_all": 0, "password": 0}

    def create_user(username, password_hash):
        calls["create_user"] += 1
        return {"id": USER_ID, "username": username, "role": "user", "status": "active", "created_at": CREATED}

    def find_user(username):
        return {
            "id": USER_ID,
            "username": username,
            "password_hash": security.hash_password("correct-horse"),
            "role": "user",
            "status": "active",
            "created_at": CREATED,
            "last_login_at": None,
        }

    def create_session(user_id, token_hash):
        calls["create_session"] += 1
        return {"session_id": "s-1", "expires_at": CREATED}

    def find_session_user(token_hash):
        return {"session_id": "s-1", "user_id": USER_ID, "username": "alice", "created_at": CREATED, "last_login_at": None}

    def touch_last_login(user_id):
        calls["touch"] = calls.get("touch", 0) + 1

    def revoke_session(session_id):
        calls["revoke"] += 1

    def revoke_all_sessions(user_id):
        calls["revoke_all"] += 1

    def update_password(user_id, password_hash):
        calls["password"] += 1

    monkeypatch.setattr(auth_store, "create_user", create_user)
    monkeypatch.setattr(auth_store, "find_user", find_user)
    monkeypatch.setattr(auth_store, "create_session", create_session)
    monkeypatch.setattr(auth_store, "find_session_user", find_session_user)
    monkeypatch.setattr(auth_store, "touch_last_login", touch_last_login)
    monkeypatch.setattr(auth_store, "revoke_session", revoke_session)
    monkeypatch.setattr(auth_store, "revoke_all_sessions", revoke_all_sessions)
    monkeypatch.setattr(auth_store, "update_password", update_password)
    return calls


def login_as(client):
    client.cookies.set("session", SESSION_TOKEN)
    return client


def test_register_requires_separate_login(client, fake_store):
    response = post_auth(client, "register", json={"username": "Alice", "password": "correct-horse"})
    assert response.status_code == 201
    body = response.json()
    assert body["data"]["username"] == "alice"
    assert body["request_id"]
    assert client.cookies.get("session") is None
    assert response.headers["cache-control"] == "no-store"
    assert fake_store["create_user"] == 1 and fake_store["create_session"] == 0
    assert client.get("/api/v1/auth/me").status_code == 401

    login = post_auth(client, "login", json={"username": "alice", "password": "correct-horse"})
    assert login.status_code == 200
    assert client.cookies.get("session")
    assert fake_store["create_session"] == 1
    assert client.get("/api/v1/auth/me").json()["data"]["username"] == "alice"


def test_register_clears_previous_browser_session(client, fake_store):
    assert post_auth(client, "login", json={"username": "alice", "password": "correct-horse"}).status_code == 200
    response = post_auth(client, "register", json={"username": "bob", "password": "correct-horse"})
    assert response.status_code == 201
    assert client.cookies.get("session") is None
    assert client.get("/api/v1/auth/me").status_code == 401
    assert fake_store["create_session"] == 1


def test_register_rejects_weak_password(client, fake_store):
    response = post_auth(client, "register", json={"username": "alice", "password": "short"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "WEAK_PASSWORD"


def test_register_rejects_bad_username(client, fake_store):
    response = post_auth(client, "register", json={"username": "ab", "password": "correct-horse"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_register_duplicate_returns_409(client, monkeypatch):
    def boom(username, password_hash):
        raise ServiceError("USERNAME_TAKEN", "taken")

    monkeypatch.setattr(auth_store, "create_user", boom)
    response = post_auth(client, "register", json={"username": "alice", "password": "correct-horse"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "USERNAME_TAKEN"


def test_login_success_sets_cookie(client, fake_store):
    response = post_auth(client, "login", json={"username": "alice", "password": "correct-horse"})
    assert response.status_code == 200
    assert response.json()["data"]["username"] == "alice"
    assert response.cookies.get("session")
    assert fake_store["create_session"] == 1


def test_login_failure_then_rate_limited_with_retry_after(client, fake_store):
    for _ in range(5):
        response = post_auth(client, "login", json={"username": "alice", "password": "wrong-password"})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "AUTH_FAILED"
    blocked = post_auth(client, "login", json={"username": "alice", "password": "wrong-password"})
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    assert int(blocked.headers["Retry-After"]) > 0


def test_me_requires_session(client, fake_store):
    anonymous = client.get("/api/v1/auth/me")
    assert anonymous.status_code == 401
    assert anonymous.json()["error"]["code"] == "AUTH_REQUIRED"

    login_as(client)
    authed = client.get("/api/v1/auth/me")
    assert authed.status_code == 200
    assert authed.json()["data"]["username"] == "alice"


def test_expired_session_returns_401(client, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    monkeypatch.setattr(auth_store, "find_session_user", lambda token_hash: None)
    client.cookies.set("session", SESSION_TOKEN)
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SESSION_EXPIRED"


def test_csrf_endpoint_returns_signed_token_and_cookie(client):
    response = client.get("/api/v1/auth/csrf")
    assert response.status_code == 200
    token = response.json()["data"]["csrf_token"]
    assert token and "." in token
    assert response.cookies.get("csrf") == token
    assert response.headers["cache-control"] == "no-store"


def test_logout_requires_csrf(client, fake_store):
    login_as(client)
    without = client.post("/api/v1/auth/logout")
    assert without.status_code == 403
    assert without.json()["error"]["code"] == "CSRF_REJECTED"

    with_token = client.post("/api/v1/auth/logout", headers=csrf_headers(client))
    assert with_token.status_code == 204
    assert fake_store["revoke"] == 1


def test_change_password_flow(client, fake_store):
    login_as(client)
    wrong = client.post(
        "/api/v1/auth/password",
        json={"current_password": "nope-wrong", "new_password": "another-pass"},
        headers=csrf_headers(client),
    )
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "AUTH_FAILED"

    ok = client.post(
        "/api/v1/auth/password",
        json={"current_password": "correct-horse", "new_password": "another-pass"},
        headers=csrf_headers(client),
    )
    assert ok.status_code == 204
    assert fake_store["password"] == 1 and fake_store["revoke_all"] == 1


def test_change_password_requires_csrf(client, fake_store):
    login_as(client)
    response = client.post(
        "/api/v1/auth/password",
        json={"current_password": "correct-horse", "new_password": "another-pass"},
    )
    assert response.status_code == 403


@pytest.mark.parametrize("mode", ["login", "register"])
def test_anonymous_auth_checks_origin_and_token(client, fake_store, mode):
    path = f"/api/v1/auth/{mode}"
    body = {"username": "alice", "password": "correct-horse"}
    assert client.post(path, json=body).status_code == 403
    headers = csrf_headers(client)
    assert client.post(path, json=body, headers={**headers, "Origin": "https://untrusted.invalid"}).status_code == 403
    assert fake_store["create_session"] == 0


def test_unknown_login_still_invokes_password_verification(client, fake_store, monkeypatch):
    seen = []
    monkeypatch.setattr(auth_store, "find_user", lambda username: None)
    monkeypatch.setattr(security, "verify_password", lambda password_hash, _: seen.append(password_hash) or False)
    result = post_auth(client, "login", json={"username": "unknown", "password": "correct-horse"})
    assert result.status_code == 401
    assert seen == [security.UNKNOWN_ACCOUNT_HASH]
