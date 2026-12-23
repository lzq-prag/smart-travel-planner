"""账号与会话接口（F00）：注册、登录、登出、当前账号、改密、CSRF 令牌。

契约见 docs/openapi.yaml 与设计文档 8.2。CSRF 采用文档 6.3 的签名令牌方案：
GET /auth/csrf 下发绑定当前会话（匿名时绑定匿名凭证）的 HMAC 令牌，
变更请求必须带 X-CSRF-Token，否则 403 CSRF_REJECTED。
"""
import asyncio
import hmac
import os
from urllib.parse import urlsplit

from dotenv import dotenv_values
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app import auth_store, rate_limit, security
from app.config import ROOT
from app.errors import ServiceError
from app.main_helpers import envelope

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

SESSION_COOKIE = "session"
CSRF_COOKIE = "csrf"
ANON_COOKIE = "csrf_anon"
SESSION_MAX_AGE = 30 * 24 * 3600


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegisterBody(StrictBody):
    username: str
    password: str


class LoginBody(StrictBody):
    username: str
    password: str


class ChangePasswordBody(StrictBody):
    current_password: str
    new_password: str


def _secret() -> str:
    value = os.environ.get("SESSION_SECRET") or dotenv_values(ROOT / ".env").get("SESSION_SECRET")
    if not value:
        raise ServiceError("CONFIGURATION_MISSING", "SESSION_SECRET is not configured")
    return value


def normalise_username(raw: str) -> str:
    username = raw.strip().lower()
    if not 3 <= len(username) <= 32 or not all(c.isascii() and (c.isalnum() or c == "_") for c in username):
        raise ServiceError("VALIDATION_ERROR", "Username must be 3-32 letters, digits or underscore")
    return username


def check_password_rule(password: str) -> None:
    if not 8 <= len(password) <= 64:
        raise ServiceError("WEAK_PASSWORD", "Password must be 8-64 characters")


def _client_source(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _binding(request: Request) -> str:
    """CSRF 绑定值：有会话时用会话令牌摘要，否则用匿名凭证。"""
    session_token = request.cookies.get(SESSION_COOKIE)
    if session_token:
        return "s:" + security.digest(session_token)
    anon = request.cookies.get(ANON_COOKIE)
    return "a:" + anon if anon else ""


async def current_user(request: Request) -> dict:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise ServiceError("AUTH_REQUIRED", "Login required")
    user = await asyncio.to_thread(auth_store.find_session_user, security.digest(token))
    if not user:
        raise ServiceError("SESSION_EXPIRED", "Session is invalid or expired")
    return user


async def require_csrf(request: Request) -> None:
    origin = request.headers.get("Origin")
    if origin is None:
        try:
            referer = urlsplit(request.headers.get("Referer", ""))
            origin = f"{referer.scheme}://{referer.netloc}"
        except ValueError:
            origin = ""
    frontend = os.environ.get("FRONTEND_ORIGIN", "http://127.0.0.1:5173").rstrip("/")
    if origin not in (frontend, str(request.base_url).rstrip("/")):
        raise ServiceError("CSRF_REJECTED", "Untrusted request origin")
    token = request.headers.get(security.CSRF_HEADER, "")
    binding = _binding(request)
    cookie = request.cookies.get(CSRF_COOKIE, "")
    if not token or not binding or not hmac.compare_digest(token.encode(), cookie.encode()):
        raise ServiceError("CSRF_REJECTED", "Missing CSRF token")
    if not security.verify_csrf_token(_secret(), binding, token):
        raise ServiceError("CSRF_REJECTED", "Invalid CSRF token")


def _user_payload(user: dict) -> dict:
    return {
        "user_id": str(user.get("id") or user.get("user_id")),
        "username": user["username"],
        "created_at": user["created_at"].isoformat(),
        "last_login_at": user["last_login_at"].isoformat() if user.get("last_login_at") else None,
    }


def _session_response(data: dict, request: Request, token: str, status: int = 200) -> JSONResponse:
    response = envelope(data, request, status=status)
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_MAX_AGE, httponly=True, samesite="lax", path="/",
        secure=request.url.scheme == "https",
    )
    response.delete_cookie(ANON_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return response


@router.get("/csrf")
async def issue_csrf(request: Request):
    """匿名或登录均可；返回签名令牌并写入 csrf Cookie，禁止缓存。"""
    binding = _binding(request)
    if not binding:
        anon_id = security.new_session_token()
        binding = "a:" + anon_id
    else:
        anon_id = None

    token = security.issue_csrf_token(_secret(), binding)
    response = envelope({"csrf_token": token}, request)
    if anon_id:
        response.set_cookie(ANON_COOKIE, anon_id, httponly=True, samesite="lax", path="/",
                            secure=request.url.scheme == "https")
    # csrf Cookie 按文档设置 HttpOnly；前端从响应体取 token 放进请求头。
    response.set_cookie(CSRF_COOKIE, token, httponly=True, samesite="lax", path="/",
                        secure=request.url.scheme == "https")
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/register", status_code=201)
async def register(body: RegisterBody, request: Request, _: None = Depends(require_csrf)):
    username = normalise_username(body.username)
    check_password_rule(body.password)
    password_hash = await asyncio.to_thread(security.hash_password, body.password)
    user = await asyncio.to_thread(auth_store.create_user, username, password_hash)
    response = envelope(_user_payload(user), request, status=201)
    response.headers["Cache-Control"] = "no-store"
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    response.delete_cookie(ANON_COOKIE, path="/")
    return response


@router.post("/login")
async def login(body: LoginBody, request: Request, _: None = Depends(require_csrf)):
    username = body.username.strip().lower()
    source = _client_source(request)
    wait = rate_limit.retry_after("login", username, source)
    if wait:
        raise ServiceError("RATE_LIMITED", "Too many login attempts", {"retry_after": wait})

    user = await asyncio.to_thread(auth_store.find_user, username)
    active_user = user if user and user["status"] == "active" else None
    password_hash = active_user["password_hash"] if active_user else security.UNKNOWN_ACCOUNT_HASH
    verified = await asyncio.to_thread(security.verify_password, password_hash, body.password)
    if not active_user or not verified:
        rate_limit.record_failure("login", username, source)
        raise ServiceError("AUTH_FAILED", "Invalid username or password")

    rate_limit.reset("login", username, source)
    await asyncio.to_thread(auth_store.touch_last_login, active_user["id"])
    token = security.new_session_token()
    session = await asyncio.to_thread(auth_store.create_session, active_user["id"], security.digest(token))
    payload = _user_payload(active_user) | {"expires_at": session["expires_at"].isoformat()}
    return _session_response(payload, request, token)


@router.post("/logout", status_code=204)
async def logout(request: Request, user: dict = Depends(current_user), _: None = Depends(require_csrf)):
    await asyncio.to_thread(auth_store.revoke_session, user["session_id"])
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    response.delete_cookie(ANON_COOKIE, path="/")
    return response


@router.get("/me")
async def me(request: Request, user: dict = Depends(current_user)):
    return envelope(_user_payload(user), request)


@router.post("/password", status_code=204)
async def change_password(
    body: ChangePasswordBody,
    request: Request,
    user: dict = Depends(current_user),
    _: None = Depends(require_csrf),
):
    source = _client_source(request)
    wait = rate_limit.retry_after("password", user["username"], source)
    if wait:
        raise ServiceError("RATE_LIMITED", "Too many attempts", {"retry_after": wait})
    check_password_rule(body.new_password)

    stored = await asyncio.to_thread(auth_store.find_user, user["username"])
    verified = stored and await asyncio.to_thread(
        security.verify_password, stored["password_hash"], body.current_password
    )
    if not verified:
        rate_limit.record_failure("password", user["username"], source)
        raise ServiceError("AUTH_FAILED", "Current password is incorrect")

    password_hash = await asyncio.to_thread(security.hash_password, body.new_password)
    await asyncio.to_thread(auth_store.update_password, user["user_id"], password_hash)
    await asyncio.to_thread(auth_store.revoke_all_sessions, user["user_id"])
    rate_limit.reset("password", user["username"], source)
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return response
