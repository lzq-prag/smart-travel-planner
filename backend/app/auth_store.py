"""账号与会话的数据库读写（同步 psycopg，调用方放在线程池里执行）。

表结构见 database/migrations/002_users.sql。这里不缓存连接：单用户演示场景下按需建连
足够，等出现并发压力再引入连接池。
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg

from app.db import database_url
from app.errors import ServiceError

SESSION_TTL = timedelta(days=30)


def _connect():
    url = database_url()
    if not url:
        raise ServiceError("CONFIGURATION_MISSING", "DATABASE_URL is not configured")
    return psycopg.connect(url)


def create_user(username: str, password_hash: str) -> dict:
    try:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                """insert into users (id, username, password_hash)
                   values (%s, %s, %s) returning id, username, role, status, created_at""",
                (uuid4(), username, password_hash),
            )
            row = cur.fetchone()
            return {"id": row[0], "username": row[1], "role": row[2], "status": row[3], "created_at": row[4]}
    except psycopg.errors.UniqueViolation:
        raise ServiceError("USERNAME_TAKEN", "Username is already taken") from None


def find_user(username: str) -> dict | None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "select id, username, password_hash, role, status, created_at, last_login_at from users where username = %s",
            (username,),
        )
        row = cur.fetchone()
    if not row:
        return None
    keys = ("id", "username", "password_hash", "role", "status", "created_at", "last_login_at")
    return dict(zip(keys, row))


def touch_last_login(user_id) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("update users set last_login_at = now() where id = %s", (user_id,))


def update_password(user_id, password_hash: str) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("update users set password_hash = %s where id = %s", (password_hash, user_id))


def create_session(user_id, token_hash: str) -> dict:
    expires_at = datetime.now(timezone.utc) + SESSION_TTL
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """insert into user_sessions (id, user_id, token_hash, expires_at)
               values (%s, %s, %s, %s) returning id, expires_at""",
            (uuid4(), user_id, token_hash, expires_at),
        )
        row = cur.fetchone()
    return {"session_id": row[0], "expires_at": row[1]}


def find_session_user(token_hash: str) -> dict | None:
    """按令牌摘要取会话与账号；过期、撤销或账号停用一律视为无效。"""
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select s.id, s.user_id, s.expires_at, s.revoked_at, u.username, u.status,
                      u.created_at, u.last_login_at
               from user_sessions s join users u on u.id = s.user_id
               where s.token_hash = %s""",
            (token_hash,),
        )
        row = cur.fetchone()
    if not row:
        return None
    session_id, user_id, expires_at, revoked_at, username, status, created_at, last_login_at = row
    if revoked_at is not None or expires_at <= datetime.now(timezone.utc) or status != "active":
        return None
    return {
        "session_id": session_id,
        "user_id": user_id,
        "username": username,
        "created_at": created_at,
        "last_login_at": last_login_at,
    }


def revoke_session(session_id) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("update user_sessions set revoked_at = now() where id = %s and revoked_at is null", (session_id,))


def revoke_all_sessions(user_id) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("update user_sessions set revoked_at = now() where user_id = %s and revoked_at is null", (user_id,))


def delete_user(username: str) -> None:
    """仅用于本地联调清理测试账号。"""
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("delete from users where username = %s", (username,))
