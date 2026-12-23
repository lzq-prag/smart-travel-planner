"""已确认版本的七天只读分享；token 是访问凭证，不能写入日志。"""
import re
import secrets
from datetime import timedelta
from uuid import uuid4

import psycopg

from app import itinerary_store
from app.db import database_url
from app.errors import ServiceError


SHARE_TTL = timedelta(days=7)
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,64}$")


def _connect():
    return psycopg.connect(database_url())


def create_share(owner_user_id: str, itinerary_id: str, revision_id: str) -> dict:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select r.status from revisions r join itineraries i on i.id = r.itinerary_id
               where i.id = %s and i.owner_user_id = %s and i.deleted_at is null and r.id = %s
               for share of i, r""",
            (itinerary_id, owner_user_id, revision_id),
        )
        row = cur.fetchone()
        if row is None:
            raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
        if row[0] != "confirmed":
            raise ServiceError("VALIDATION_ERROR", "Only confirmed revisions can be shared")
        share_id, token = uuid4(), secrets.token_urlsafe(32)
        cur.execute(
            """insert into share_links (id, owner_user_id, itinerary_id, revision_id, token, expires_at)
               values (%s, %s, %s, %s, %s, now() + %s) returning expires_at""",
            (share_id, owner_user_id, itinerary_id, revision_id, token, SHARE_TTL),
        )
        expires_at = cur.fetchone()[0]
    return {"share_id": str(share_id), "path": f"/shared/{token}", "expires_at": expires_at.isoformat()}


def list_shares(owner_user_id: str, itinerary_id: str) -> list[dict] | None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("""select 1 from itineraries where id = %s and owner_user_id = %s and deleted_at is null""",
                    (itinerary_id, owner_user_id))
        if cur.fetchone() is None:
            return None
        cur.execute(
            """select id, revision_id, token, expires_at, created_at,
                      case when revoked_at is not null then 'revoked'
                           when expires_at <= now() then 'expired' else 'active' end
               from share_links where owner_user_id = %s and itinerary_id = %s
               order by created_at desc, id desc limit 20""",
            (owner_user_id, itinerary_id),
        )
        rows = cur.fetchall()
    return [{"share_id": str(share_id), "revision_id": str(revision_id), "status": status,
             "path": f"/shared/{token}" if status == "active" else None,
             "expires_at": expires_at.isoformat(), "created_at": created_at.isoformat()}
            for share_id, revision_id, token, expires_at, created_at, status in rows]


def revoke_share(owner_user_id: str, share_id: str) -> bool:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("""update share_links set revoked_at = coalesce(revoked_at, now())
                       where id = %s and owner_user_id = %s returning id""", (share_id, owner_user_id))
        return cur.fetchone() is not None


def get_shared_with_metadata(token: str) -> tuple[dict, str, str] | None:
    """行程内容仍使用 RevisionView，到期时间和城市名供响应头使用。"""
    if not TOKEN_PATTERN.fullmatch(token):
        return None
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select s.owner_user_id, s.itinerary_id, s.revision_id, s.expires_at, c.name
               from share_links s join itineraries i on i.id = s.itinerary_id
               join cities c on c.code = i.city_code
               where s.token = %s and s.revoked_at is null and s.expires_at > now()
                 and i.deleted_at is null and i.owner_user_id = s.owner_user_id""", (token,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    owner, itinerary, revision, expires_at, city_name = row
    view = itinerary_store.get_revision(str(owner), str(itinerary), str(revision))
    return (view, expires_at.isoformat(), city_name) if view is not None else None


def get_shared(token: str) -> dict | None:
    result = get_shared_with_metadata(token)
    return result[0] if result is not None else None
