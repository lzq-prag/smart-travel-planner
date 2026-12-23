"""job_store 真实数据库测试（数据库不可用时自动跳过）。

覆盖：幂等复用、摘要冲突、单账号活跃任务互斥、领取、完成条件、取消、启动清扫。
"""
import asyncio
import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest
import psycopg

from app import auth_store, job_store, security
from app.db import check_database, database_url


def _db_available() -> bool:
    try:
        return asyncio.run(check_database())
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_available(), reason="PostgreSQL 不可用")


@pytest.fixture
def user():
    username = f"job_{uuid.uuid4().hex[:8]}"
    created = auth_store.create_user(username, security.hash_password("demo-password-1"))
    yield created
    auth_store.delete_user(username)


@pytest.fixture
def isolated_queue(monkeypatch):
    """使用真实数据库事务，测试任务对正在轮询的 Worker 不可见。"""
    with psycopg.connect(database_url()) as conn, conn.transaction(force_rollback=True):
        @contextmanager
        def connect():
            with conn.transaction():
                yield conn

        monkeypatch.setattr(job_store, "_connect", connect)
        yield conn


PAYLOAD = {"request": {"city_code": "350200"}}


def claim_until(job_id: str, tries: int = 10):
    """claim() 是全局队列，测试里可能有其它账号的排队任务；循环直到领到自己的。"""
    for _ in range(tries):
        claimed = job_store.claim()
        if claimed is None:
            return None
        if claimed["job_id"] == job_id:
            return claimed
    return None


def test_enqueue_is_idempotent(user):
    first = job_store.enqueue(user["id"], "generate", PAYLOAD, "key-0001")
    second = job_store.enqueue(user["id"], "generate", PAYLOAD, "key-0001")
    assert first["job_id"] == second["job_id"]
    assert second["reused"] is True


def test_same_key_different_payload_conflicts(user):
    job_store.enqueue(user["id"], "generate", PAYLOAD, "key-0002")
    with pytest.raises(Exception) as error:
        job_store.enqueue(user["id"], "generate", {"request": {"city_code": "350100"}}, "key-0002")
    assert getattr(error.value, "code", "") == "IDEMPOTENCY_CONFLICT"


def test_second_active_job_is_rejected(user):
    job_store.enqueue(user["id"], "generate", PAYLOAD, "key-0003")
    with pytest.raises(Exception) as error:
        job_store.enqueue(user["id"], "generate", PAYLOAD, "key-0004")
    assert getattr(error.value, "code", "") == "JOB_ALREADY_RUNNING"


def test_claim_then_finish_success(user):
    job = job_store.enqueue(user["id"], "generate", PAYLOAD, "key-0005")
    claimed = claim_until(job["job_id"])
    assert claimed is not None and claimed["job_id"] == job["job_id"]
    revision_id = str(uuid.uuid4())
    assert job_store.finish_success(claimed["job_id"], revision_id) is True
    detail = job_store.get_for_owner(user["id"], job["job_id"])
    assert detail["status"] == "succeeded" and detail["stage"] == "completed"


def test_cancelled_job_does_not_accept_result(user):
    job = job_store.enqueue(user["id"], "generate", PAYLOAD, "key-0006")
    claimed = claim_until(job["job_id"])
    assert job_store.cancel(user["id"], claimed["job_id"]) == "cancelled"
    assert job_store.finish_success(claimed["job_id"], str(uuid.uuid4())) is False
    detail = job_store.get_for_owner(user["id"], job["job_id"])
    assert detail["status"] == "cancelled"


def test_sweep_marks_stale_running_failed(user):
    job = job_store.enqueue(user["id"], "generate", PAYLOAD, "key-0007")
    claimed = claim_until(job["job_id"])
    job_store.sweep_stale()
    assert job_store.get_for_owner(user["id"], claimed["job_id"])["status"] == "running"
    with psycopg.connect(database_url()) as conn:
        conn.execute("update jobs set heartbeat_at = now() - interval '31 seconds' where id = %s",
                     (claimed["job_id"],))
    assert job_store.sweep_stale() >= 1
    detail = job_store.get_for_owner(user["id"], job["job_id"])
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "WORKER_INTERRUPTED"


def test_finished_job_cannot_be_cancelled(user):
    job = job_store.enqueue(user["id"], "generate", PAYLOAD, "key-0008")
    claimed = claim_until(job["job_id"])
    job_store.finish_failure(claimed["job_id"], "INVALID_MODEL_OUTPUT")
    with pytest.raises(Exception) as error:
        job_store.cancel(user["id"], claimed["job_id"])
    assert getattr(error.value, "code", "") == "VERSION_CONFLICT"


def test_requeue_resets_state_and_claim_increments_attempt(user, isolated_queue):
    job_id = job_store.enqueue(user["id"], "generate", PAYLOAD, "retry-key-01")["job_id"]
    first = claim_until(job_id)
    assert first is not None and first["attempt"] == 1
    isolated_queue.execute("""update jobs set stage = 'generate', error_code = 'MODEL_TIMEOUT',
                             finished_at = now() where id = %s""", (job_id,))

    assert job_store.requeue(job_id) is True
    queued = job_store.get_for_owner(user["id"], job_id)
    assert queued["status"] == "queued" and queued["stage"] == "queued"
    assert queued["error"] is None
    assert queued["progress_hint"].startswith("自动重试")
    row = isolated_queue.execute("""select attempt, error_code, deadline_at, heartbeat_at, finished_at
                                    from jobs where id = %s""", (job_id,)).fetchone()
    assert row == (1, None, None, None, None)

    second = claim_until(job_id)
    assert second is not None and second["job_id"] == first["job_id"]
    assert job_store.get_for_owner(user["id"], job_id)["progress_hint"].startswith("自动重试")
    assert second["attempt"] == job_store.MAX_ATTEMPTS == 2
    deadline, heartbeat = isolated_queue.execute(
        "select deadline_at, heartbeat_at from jobs where id = %s", (job_id,)).fetchone()
    assert deadline == second["deadline_at"]
    assert deadline - heartbeat == timedelta(seconds=job_store.DEADLINE_SECONDS)
    assert job_store.finish_failure(job_id, "RATE_LIMITED", second["attempt"]) is True
    final = job_store.get_for_owner(user["id"], job_id)
    assert final["status"] == "failed" and final["error"]["code"] == "RATE_LIMITED"


@pytest.mark.parametrize("terminal", ["cancelled", "failed"])
def test_requeue_cannot_revive_terminal_job(user, isolated_queue, terminal):
    job_id = job_store.enqueue(user["id"], "generate", PAYLOAD, "retry-key-02")["job_id"]
    assert claim_until(job_id) is not None
    if terminal == "cancelled":
        assert job_store.cancel(user["id"], job_id) == terminal
    else:
        assert job_store.finish_failure(job_id, "MODEL_TIMEOUT") is True
    assert job_store.requeue(job_id) is False
    assert job_store.get_for_owner(user["id"], job_id)["status"] == terminal


def test_requeued_job_remains_active_and_idempotent(user, isolated_queue):
    job_id = job_store.enqueue(user["id"], "generate", PAYLOAD, "retry-key-03")["job_id"]
    assert claim_until(job_id) is not None
    assert job_store.requeue(job_id) is True
    same = job_store.enqueue(user["id"], "generate", PAYLOAD, "retry-key-03")
    assert same == {"job_id": job_id, "reused": True, "status": "queued"}
    with pytest.raises(Exception) as error:
        job_store.enqueue(user["id"], "generate", PAYLOAD, "retry-key-04")
    assert getattr(error.value, "code", "") == "JOB_ALREADY_RUNNING"
    assert job_store.cancel(user["id"], job_id) == "cancelled"
    assert job_store.requeue(job_id) is False


def test_late_attempt_cannot_change_new_lease(user, isolated_queue):
    from app.errors import ServiceError

    job_id = job_store.enqueue(user["id"], "generate", PAYLOAD, "late-result")["job_id"]
    first = claim_until(job_id)["attempt"]
    assert job_store.requeue(job_id, first)
    second = claim_until(job_id)["attempt"]
    assert not job_store.requeue(job_id, first)
    assert not job_store.requeue(job_id, second)
    assert not job_store.heartbeat(job_id, first)
    assert not job_store.update_stage(job_id, "persist", first)
    assert not job_store.finish_failure(job_id, "INTERNAL_ERROR", first)
    with isolated_queue.cursor() as cur:
        with pytest.raises(ServiceError):
            job_store.commit_result(cur, job_id, str(uuid.uuid4()), first)
        assert job_store.heartbeat(job_id, second)
        assert job_store.update_stage(job_id, "persist", second)
        result = uuid.uuid4()
        job_store.commit_result(cur, job_id, str(result), second)
        assert cur.execute("select status, result_ref from jobs where id=%s", (job_id,)).fetchone() == (
            "succeeded", result)
