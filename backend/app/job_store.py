"""任务队列读写（单 Worker 模型）。

设计：`jobs` 表即队列。
- 入队：幂等键去重（同账号 + 同类型 + 同键 + 同摘要复用同一任务）；
- 领取：`FOR UPDATE SKIP LOCKED` 取最早一条 queued，转 running；
- 自动重试：生成/修改任务遇到瞬时外部错误时原任务重新入队，最多尝试 2 次；
- 完成：带 `status = 'running'` 条件更新，用户已取消的任务不会被写入结果；
- 崩溃恢复：标记心跳过期的 running 为 WORKER_INTERRUPTED，用户可以重试。
"""
import hashlib
import json
from uuid import UUID, uuid4

import psycopg

from app.db import database_url
from app.errors import ServiceError

# 领取后计时，给模型之外的检索、校验和提交留出时间。
DEADLINE_SECONDS = 120
MAX_ATTEMPTS = 2
HEARTBEAT_SECONDS = 10
LEASE_SECONDS = 30

STAGE_HINTS = {
    "queued": "排队中",
    "retrieve_or_candidates": "检索本地攻略、联网资料与地图地点",
    "generate": "生成行程",
    "validate": "校验结构、时段与预算",
    "persist": "保存行程",
    "render": "生成导出文件",
    "completed": "已完成",
}


def _connect():
    return psycopg.connect(database_url())


def request_hash(payload) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def enqueue(owner_user_id: str, job_type: str, payload: dict, idempotency_key: str) -> dict:
    with _connect() as conn, conn.cursor() as cur:
        return enqueue_in_transaction(cur, owner_user_id, job_type, payload, idempotency_key)


def enqueue_in_transaction(cur, owner_user_id: str, job_type: str, payload: dict,
                           idempotency_key: str) -> dict:
    """入队；相同幂等键且摘要一致返回原任务，摘要不同返回 409。"""
    digest = request_hash(payload)
    job_id = uuid4()
    cur.execute(
        """insert into jobs (id, owner_user_id, type, input, request_hash, idempotency_key)
           values (%s, %s, %s, %s::jsonb, %s, %s) on conflict do nothing""",
        (job_id, owner_user_id, job_type, json.dumps(payload, ensure_ascii=False),
         digest, idempotency_key),
    )
    if cur.rowcount:
        return {"job_id": str(job_id), "reused": False, "status": "queued"}
    cur.execute(
        """select id, request_hash, status from jobs
           where owner_user_id = %s and type = %s and idempotency_key = %s""",
        (owner_user_id, job_type, idempotency_key),
    )
    existing = cur.fetchone()
    if not existing:
        raise ServiceError("JOB_ALREADY_RUNNING", "Another job is already running")
    if existing[1] != digest:
        raise ServiceError("IDEMPOTENCY_CONFLICT", "Idempotency key reused with different payload")
    return {"job_id": str(existing[0]), "reused": True, "status": existing[2]}


def claim() -> dict | None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select id, owner_user_id, type, input
               from jobs where status = 'queued'
               order by created_at
               for update skip locked
               limit 1"""
        )
        row = cur.fetchone()
        if not row:
            return None
        cur.execute(
            """update jobs set status = 'running', stage = 'queued', heartbeat_at = now(),
                              attempt = attempt + 1,
                              deadline_at = now() + make_interval(secs => %s)
               where id = %s returning deadline_at, attempt""",
            (DEADLINE_SECONDS, row[0]),
        )
        deadline_at, attempt = cur.fetchone()
    return {
        "job_id": str(row[0]),
        "owner_user_id": str(row[1]),
        "type": row[2],
        "input": row[3],
        "deadline_at": deadline_at,
        "attempt": attempt,
    }


def requeue(job_id: str, attempt: int = 1) -> bool:
    """原子地重新入队仍在运行的任务，保留原任务和已用尝试次数。"""
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """update jobs set status = 'queued', stage = 'queued', error_code = null,
                              deadline_at = null, heartbeat_at = null, finished_at = null
               where id = %s and status = 'running' and attempt = %s and attempt < %s""",
            (job_id, attempt, MAX_ATTEMPTS),
        )
        return cur.rowcount == 1


def update_stage(job_id: str, stage: str, attempt: int = 1) -> bool:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """update jobs set stage = %s, heartbeat_at = now()
               where id = %s and status = 'running' and attempt = %s
                 and heartbeat_at > clock_timestamp() - make_interval(secs => %s)""",
            (stage, job_id, attempt, LEASE_SECONDS),
        )
        return cur.rowcount == 1


def heartbeat(job_id: str, attempt: int = 1) -> bool:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """update jobs set heartbeat_at = clock_timestamp()
               where id = %s and status = 'running' and attempt = %s and deadline_at > clock_timestamp()
                 and heartbeat_at > clock_timestamp() - make_interval(secs => %s)""",
            (job_id, attempt, LEASE_SECONDS),
        )
        return cur.rowcount == 1


def is_cancelled(job_id: str) -> bool:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("select status from jobs where id = %s", (job_id,))
        row = cur.fetchone()
    return bool(row) and row[0] == "cancelled"


def finish_success(job_id: str, revision_id: str, attempt: int = 1) -> bool:
    """只有仍在 running 的任务才能写入结果；被取消的任务返回 False。"""
    with _connect() as conn, conn.cursor() as cur:
        return _complete(cur, job_id, revision_id, attempt)


def _complete(cur, job_id: str, result_id: str, attempt: int = 1) -> bool:
    cur.execute(
        """update jobs set status = 'succeeded', stage = 'completed',
                          result_ref = %s, finished_at = clock_timestamp()
           where id = %s and status = 'running' and attempt = %s and deadline_at > clock_timestamp()
             and heartbeat_at > clock_timestamp() - make_interval(secs => %s)""",
        (result_id, job_id, attempt, LEASE_SECONDS),
    )
    return cur.rowcount == 1


def commit_result(cur, job_id: str, result_id: str, attempt: int = 1) -> None:
    """结果与任务状态在同一事务提交。已停止的任务回滚本次写入。"""
    if not _complete(cur, job_id, result_id, attempt):
        raise ServiceError("MODEL_TIMEOUT", "Task stopped before the result could be committed")


def finish_failure(job_id: str, error_code: str, attempt: int = 1) -> bool:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """update jobs set status = 'failed', error_code = %s, finished_at = now()
               where id = %s and status = 'running' and attempt = %s""",
            (error_code, job_id, attempt),
        )
        if not cur.rowcount:
            return False
        _fail_interrupted_exports(cur, [job_id])
        return True


def _fail_interrupted_exports(cur, job_ids) -> None:
    cur.execute(
        """update exports e set status = 'failed'
           from jobs j
           where j.id = any(%s::uuid[]) and j.type = 'export'
             and e.id = (j.input ->> 'export_id')::uuid
             and e.status in ('queued', 'running')""",
        (list(job_ids),),
    )


def sweep_stale() -> int:
    """回收已失去心跳的任务。"""
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """update jobs set status = 'failed', error_code = 'WORKER_INTERRUPTED', finished_at = now()
               where status = 'running' and (
                 heartbeat_at is null or heartbeat_at <= clock_timestamp() - make_interval(secs => %s)
               ) returning id""",
            (LEASE_SECONDS,),
        )
        ids = [row[0] for row in cur.fetchall()]
        _fail_interrupted_exports(cur, ids)
        return len(ids)


def cancel(owner_user_id: str, job_id: str) -> str | None:
    """返回取消后的状态；任务不存在或不属于该账号返回 None；已结束抛 409。"""
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "select status from jobs where id = %s and owner_user_id = %s for update",
            (job_id, owner_user_id),
        )
        row = cur.fetchone()
        if not row:
            return None
        status = row[0]
        if status == "cancelled":
            return "cancelled"
        if status not in ("queued", "running"):
            raise ServiceError("VERSION_CONFLICT", "Job already finished")
        cur.execute(
            "update jobs set status = 'cancelled', finished_at = now() where id = %s",
            (job_id,),
        )
        # 导出任务被取消时，导出记录不能继续显示“排队中”。
        _fail_interrupted_exports(cur, [job_id])
    return "cancelled"


def get_for_owner(owner_user_id: str, job_id: str) -> dict | None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select j.id, j.type, j.status, j.stage, j.result_ref, j.error_code, j.created_at,
                      r.itinerary_id, j.input, j.result_meta, j.attempt
               from jobs j
               left join revisions r on r.id = j.result_ref
               where j.id = %s and j.owner_user_id = %s""",
            (job_id, owner_user_id),
        )
        row = cur.fetchone()
    if not row:
        return None
    job_id_value, job_type, status, stage, result_ref, error_code, created_at, itinerary_id, payload, meta, attempt = row
    hint = STAGE_HINTS.get(stage)
    if job_type in ("generate", "edit") and (
        (status == "queued" and attempt > 0) or (status == "running" and attempt > 1)
    ):
        hint = "自动重试 · " + (hint or stage)
    result = None
    if result_ref and job_type == "export":
        result = {"export_id": str(result_ref)}
    elif result_ref and itinerary_id:
        result = {"itinerary_id": str(itinerary_id), "revision_id": str(result_ref)}
        if job_type == "generate" and isinstance(meta, list):
            result["variants"] = [item for entry in meta if (item := _variant(entry))]
    return {
        "job_id": str(job_id_value),
        "type": job_type,
        "status": status,
        "stage": stage,
        "progress_hint": hint,
        "result": result,
        "retry_input": _retry_input(job_type, payload) if status in ("failed", "cancelled") else None,
        "error": {"code": error_code, "message": "任务失败，可重试"} if error_code else None,
        "created_at": created_at.isoformat(),
    }


def _variant(entry) -> dict | None:
    if not isinstance(entry, dict):
        return None
    keys = ("label", "itinerary_id", "revision_id")
    if not all(isinstance(entry.get(k), str) and entry[k].strip() for k in keys):
        return None
    try:
        return {"label": entry["label"], "itinerary_id": str(UUID(entry["itinerary_id"])),
                "revision_id": str(UUID(entry["revision_id"]))}
    except ValueError:
        return None


def _retry_input(job_type: str, payload: dict) -> dict | None:
    if job_type == "generate" and "request" in payload:
        if payload.get("alternatives") in (2, 3):
            return {"request": payload["request"], "alternatives": payload["alternatives"]}
        return {"request": payload["request"]}
    if not payload.get("itinerary_id"):
        return None
    if job_type == "edit":
        edit = {"base_revision_id": payload["base_revision_id"], "instruction": payload["instruction"],
                "scope": {"day_index": payload["day_index"]}}
        if payload.get("locked_activity_keys"):
            edit["locked_activity_keys"] = payload["locked_activity_keys"]
        return {"itinerary_id": payload["itinerary_id"], "edit": edit}
    if job_type == "export":
        return {"itinerary_id": payload["itinerary_id"],
                "export": {"revision_id": payload["revision_id"], "format": payload["format"]}}
    return None
