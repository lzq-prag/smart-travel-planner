"""导出幂等与取消同步的回归测试（真实数据库，不可用时跳过）。

对应两个已修复缺陷：
1. 同一幂等键重试导出会 409 并留下重复记录；
2. 取消导出任务后列表仍显示排队。
"""
import asyncio
import uuid

import psycopg
import pytest

from app import auth_store, job_store, revision_store, security
from app.db import check_database, database_url
from app.errors import ServiceError


def _db_available() -> bool:
    try:
        return asyncio.run(check_database())
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_available(), reason="PostgreSQL 不可用")

REQUEST = {"city_code": "350200", "days": 2, "people": 2, "budget_fen": 300000,
           "currency": "CNY", "excluded_costs": ["intercity_transport"],
           "preferences": [], "pace": "normal", "notes": "", "start_date": None}


@pytest.fixture
def env():
    username = f"exp_{uuid.uuid4().hex[:8]}"
    user = auth_store.create_user(username, security.hash_password("demo-password-1"))
    itinerary_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            """insert into itineraries (id, owner_user_id, title, city_code, status)
               values (%s, %s, '导出测试', '350200', 'draft')""",
            (itinerary_id, user["id"]),
        )
        cur.execute(
            """insert into revisions (id, itinerary_id, revision_no, status, request_snapshot, total_fen)
               values (%s, %s, 1, 'candidate', %s::jsonb, 0)""",
            (revision_id, itinerary_id, psycopg.types.json.Json(REQUEST)),
        )
    revision_store.confirm_revision(user["id"], str(itinerary_id), str(revision_id), None)
    yield {"user": user, "itinerary_id": str(itinerary_id), "revision_id": str(revision_id)}
    auth_store.delete_user(username)


def count_exports(owner_id: str) -> int:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select count(*) from exports where owner_user_id = %s", (owner_id,))
        return cur.fetchone()[0]


def export_status(export_id: str) -> str:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select status from exports where id = %s", (export_id,))
        return cur.fetchone()[0]


def test_same_key_returns_same_job_and_single_record(env):
    first = revision_store.enqueue_export(env["user"]["id"], env["itinerary_id"], env["revision_id"],
                                          "markdown", "key-export-1")
    second = revision_store.enqueue_export(env["user"]["id"], env["itinerary_id"], env["revision_id"],
                                           "markdown", "key-export-1")
    assert first == second, "同键重试必须复用同一个任务"
    assert count_exports(env["user"]["id"]) == 1, "同键重试不能留下重复导出记录"


def test_same_key_different_format_conflicts(env):
    revision_store.enqueue_export(env["user"]["id"], env["itinerary_id"], env["revision_id"],
                                  "markdown", "key-export-2")
    with pytest.raises(ServiceError) as error:
        revision_store.enqueue_export(env["user"]["id"], env["itinerary_id"], env["revision_id"],
                                      "pdf", "key-export-2")
    assert error.value.code == "IDEMPOTENCY_CONFLICT"
    assert count_exports(env["user"]["id"]) == 1, "冲突时不得新增导出记录"


def test_cancel_export_job_marks_record_failed(env):
    job_id = revision_store.enqueue_export(env["user"]["id"], env["itinerary_id"], env["revision_id"],
                                           "markdown", "key-export-3")
    export_id = revision_store.export_id_for(env["user"]["id"], "key-export-3")
    assert export_status(export_id) == "queued"

    assert job_store.cancel(env["user"]["id"], job_id) == "cancelled"
    assert export_status(export_id) == "failed", "取消后导出记录不能继续显示排队"

    items = revision_store.list_exports(env["user"]["id"], env["itinerary_id"])
    assert items and items[0]["status"] == "failed"
    assert items[0]["download_url"] is None
