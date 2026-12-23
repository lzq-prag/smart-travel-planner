"""版本与导出的写操作（C/D 档）：确认、放弃、逻辑删除、导出记录。

读取侧（itinerary_store）与写入侧分开，避免只读接口误带写逻辑。
所有写操作都校验 owner_user_id；不匹配与不存在统一按 404 处理。
"""
from datetime import datetime, time, timedelta, timezone
from uuid import UUID, uuid4, uuid5

import psycopg
from psycopg.types.json import Json

from app import itinerary_store, job_store
from app.budget_text import plan_warnings
from app.db import database_url
from app.errors import ServiceError
from app.plan_writer import write_plan
from app.schemas import Activity, BudgetItem, Plan, TripRequest

EXPORT_TTL = timedelta(days=1)


def _connect():
    return psycopg.connect(database_url())


def load_plan(cur, revision_id: str) -> Plan:
    cur.execute(
        """select activity_key, day_index, order_index, kind, title, poi_id,
                  start_time, end_time, duration_min, evidence_ids, transport_note
           from activities where revision_id = %s order by day_index, order_index""",
        (revision_id,),
    )
    activities = [
        Activity(
            activity_key=row[0], day_index=row[1], order_index=row[2], kind=row[3], title=row[4],
            poi_id=str(row[5]) if row[5] else None, start_time=row[6], end_time=row[7],
            duration_min=row[8], evidence_ids=row[9] or [], transport_note=row[10],
        )
        for row in cur.fetchall()
    ]
    cur.execute(
        """select b.day_index, b.category, b.amount_fen, b.basis, a.activity_key
           from budget_items b left join activities a on a.id = b.activity_id
           where b.revision_id = %s order by b.day_index, b.category, b.id""",
        (revision_id,),
    )
    budget_items = [
        BudgetItem(day_index=row[0], category=row[1], amount_fen=row[2], basis=row[3], activity_key=row[4])
        for row in cur.fetchall()
    ]
    cur.execute("select warnings from revisions where id = %s", (revision_id,))
    warnings_row = cur.fetchone()
    return Plan(activities=activities, budget_items=budget_items,
                warnings=list(warnings_row[0]) if warnings_row else [])


def load_request(cur, revision_id: str) -> TripRequest:
    cur.execute("select request_snapshot from revisions where id = %s", (revision_id,))
    row = cur.fetchone()
    if not row:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    return TripRequest.model_validate(row[0])


def places_of_revision(revision_id: str):
    """基线版本已核验的地点：编辑时未修改的天仍引用它们，校验白名单必须包含。"""
    from app.adapters.maps import Place

    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select distinct p.id, p.city_code, p.name, p.address, p.lng, p.lat
               from activities a join pois p on p.id = a.poi_id
               where a.revision_id = %s""",
            (revision_id,),
        )
        rows = cur.fetchall()
    return [
        Place(poi_id=str(row[0]), city_code=row[1], name=row[2], address=row[3] or "",
              lng=float(row[4]), lat=float(row[5]))
        for row in rows
    ]


def evidence_of_revision(revision_id: str) -> dict[str, dict]:
    """基线版本的证据快照：未修改的活动仍带原 evidence_ids。"""
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "select id, source_type, snapshot, chunk_id, poi_id from evidence where revision_id = %s",
            (revision_id,),
        )
        rows = cur.fetchall()
    result = {}
    for evidence_id, source_type, snapshot, chunk_id, poi_id in rows:
        meta = dict(snapshot or {})
        meta.setdefault("source_type", source_type)
        # 基线证据的主键是本版本内的 evidence.id，不是原始 chunk/poi id；
        # 写新版本时必须带上原始引用，否则会把它当成 chunk_id 写入而触发外键失败。
        if chunk_id:
            meta.setdefault("chunk_id", str(chunk_id))
        if poi_id:
            meta.setdefault("poi_id", str(poi_id))
        result[str(evidence_id)] = meta
    return result


def check_edit_scope(owner_user_id: str, itinerary_id: str, base_revision_id: str, day_index: int,
                     locked_keys: list[str] | None = None) -> TripRequest:
    """编辑前校验归属与范围：day_index 必须落在该版本需求的天数内。"""
    with _connect() as conn, conn.cursor() as cur:
        request = _check_edit_base(cur, itinerary_id, base_revision_id, owner_user_id)
        if not 1 <= day_index <= request.days:
            raise ServiceError("VALIDATION_ERROR", "day_index out of range")
        if locked_keys:
            cur.execute("select activity_key from activities where revision_id = %s and day_index = %s",
                        (base_revision_id, day_index))
            allowed = {row[0] for row in cur.fetchall()}
            if len(set(locked_keys)) != len(locked_keys) or not allowed.issuperset(locked_keys):
                raise ServiceError("VALIDATION_ERROR", "Locked activities must belong to the edited day")
    return request


def _check_edit_base(cur, itinerary_id: str, base_revision_id: str,
                     owner_user_id: str | None) -> TripRequest:
    cur.execute(
        """select r.request_snapshot, r.status, i.current_revision_id from revisions r
           join itineraries i on i.id = r.itinerary_id
           where r.id = %s and i.id = %s and i.deleted_at is null
             and (%s::uuid is null or i.owner_user_id = %s)
           for update of i""",
        (base_revision_id, itinerary_id, owner_user_id, owner_user_id),
    )
    row = cur.fetchone()
    if not row:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    if row[1] != "confirmed" or str(row[2]) != base_revision_id:
        raise ServiceError("VERSION_CONFLICT", "Only the current confirmed revision can be edited")
    return TripRequest.model_validate(row[0])


def create_candidate(itinerary_id: str, base_revision_id: str, request: TripRequest,
                     plan: Plan, evidence: dict, summary: str, *,
                     owner_user_id: str | None = None, day_index: int | None = None,
                     job_id: str | None = None, attempt: int = 1) -> str:
    """写入新的 candidate 版本（不触碰 current_revision_id）。"""
    with _connect() as conn, conn.cursor() as cur:
        _check_edit_base(cur, itinerary_id, base_revision_id, owner_user_id)
        cur.execute(
            "select coalesce(max(revision_no), 0) + 1 from revisions where itinerary_id = %s",
            (itinerary_id,),
        )
        revision_no = cur.fetchone()[0]
        revision_id = uuid4()
        cur.execute(
            """insert into revisions (id, itinerary_id, revision_no, parent_revision_id, status,
                                      request_snapshot, summary, total_fen, warnings, edit_day_index)
               values (%s, %s, %s, %s, 'candidate', %s, %s, 0, %s, %s)""",
            (revision_id, itinerary_id, revision_no, base_revision_id,
             Json(request.model_dump(mode="json")), summary, Json(plan_warnings(request.days, plan)), day_index),
        )
        total = write_plan(cur, revision_id, plan, evidence, request)
        cur.execute("update revisions set total_fen = %s where id = %s", (total, revision_id))
        if job_id is not None:
            job_store.commit_result(cur, job_id, str(revision_id), attempt)
    return str(revision_id)


def confirm_revision(owner_user_id: str, itinerary_id: str, revision_id: str,
                     expected_current_id: str | None) -> str:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select current_revision_id from itineraries
               where id = %s and owner_user_id = %s and deleted_at is null
               for update""",
            (itinerary_id, owner_user_id),
        )
        row = cur.fetchone()
        if not row:
            raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
        current = str(row[0]) if row[0] else None
        if current != (expected_current_id or None):
            raise ServiceError("VERSION_CONFLICT", "Current revision changed")

        cur.execute(
            "select status, parent_revision_id from revisions where id = %s and itinerary_id = %s",
            (revision_id, itinerary_id),
        )
        target = cur.fetchone()
        if not target:
            raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
        if target[0] != "candidate":
            raise ServiceError("VERSION_CONFLICT", "Only candidate revisions can be confirmed")
        if target[1] != row[0]:
            raise ServiceError("VERSION_CONFLICT", "Candidate was based on a different revision")

        if current:
            cur.execute(
                "update revisions set status = 'rejected' where id = %s and status = 'confirmed'",
                (current,),
            )
        cur.execute("update revisions set status = 'confirmed' where id = %s", (revision_id,))
        cur.execute(
            "update itineraries set status = 'confirmed', current_revision_id = %s where id = %s",
            (revision_id, itinerary_id),
        )
    return revision_id


def delete_revision_candidate(owner_user_id: str, itinerary_id: str, revision_id: str) -> str:
    """返回 'deleted' 或 'already'；已确认版本 409；不存在 404。"""
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select 1 from itineraries
               where id = %s and owner_user_id = %s and deleted_at is null for update""",
            (itinerary_id, owner_user_id),
        )
        if not cur.fetchone():
            raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
        cur.execute(
            "select status from revisions where id = %s and itinerary_id = %s",
            (revision_id, itinerary_id),
        )
        row = cur.fetchone()
        if not row:
            raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
        status = row[0]
        if status == "confirmed":
            raise ServiceError("VERSION_CONFLICT", "Confirmed revision cannot be discarded")
        if status == "rejected":
            return "already"
        # 软放弃：保留版本行与证据，便于追溯；重复放弃因此可以幂等返回成功。
        cur.execute("update revisions set status = 'rejected' where id = %s", (revision_id,))
    return "deleted"


def soft_delete_itinerary(owner_user_id: str, itinerary_id: str, *, draft_only: bool = False) -> bool:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """update itineraries set status = 'deleted', deleted_at = now()
               where id = %s and owner_user_id = %s and deleted_at is null
                 and (not %s or (status = 'draft' and current_revision_id is null))""",
            (itinerary_id, owner_user_id, draft_only),
        )
        return cur.rowcount == 1


EXPORT_NAMESPACE = UUID("6f1a4d5e-2b7c-4f8a-9d31-0c5b8a7e4d21")


def export_id_for(owner_user_id: str, idempotency_key: str) -> str:
    """同一账号 + 同一幂等键 → 同一导出记录，避免重复入队时留下孤儿记录。"""
    return str(uuid5(EXPORT_NAMESPACE, f"{owner_user_id}:{idempotency_key}"))


def enqueue_export(owner_user_id: str, itinerary_id: str, revision_id: str,
                   fmt: str, idempotency_key: str) -> str:
    """创建导出记录并入队，返回 job_id；同键重试复用同一条记录与同一个任务。"""
    export_id = export_id_for(owner_user_id, idempotency_key)
    payload = {"export_id": export_id, "revision_id": revision_id, "itinerary_id": itinerary_id,
               "format": fmt}
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select r.status from revisions r
               join itineraries i on i.id = r.itinerary_id
               where r.id = %s and i.id = %s and i.owner_user_id = %s and i.deleted_at is null""",
            (revision_id, itinerary_id, owner_user_id),
        )
        row = cur.fetchone()
        if not row:
            raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
        cur.execute("select revision_id, format from exports where id = %s", (export_id,))
        existing = cur.fetchone()
        if existing and (str(existing[0]), existing[1]) != (revision_id, fmt):
            raise ServiceError("IDEMPOTENCY_CONFLICT", "Idempotency key reused with different payload")
        result = job_store.enqueue_in_transaction(cur, owner_user_id, "export", payload, idempotency_key)
        if not result["reused"] and row[0] != "confirmed":
            raise ServiceError("VALIDATION_ERROR", "Only confirmed revisions can be exported")
        cur.execute(
            """insert into exports (id, owner_user_id, revision_id, format, status, expires_at)
               values (%s, %s, %s, %s, 'queued', now() + %s)
               on conflict (id) do nothing""",
            (export_id, owner_user_id, revision_id, fmt, EXPORT_TTL),
        )
    return result["job_id"]


def create_export(owner_user_id: str, itinerary_id: str, revision_id: str, fmt: str) -> str:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select r.status from revisions r
               join itineraries i on i.id = r.itinerary_id
               where r.id = %s and i.id = %s and i.owner_user_id = %s and i.deleted_at is null""",
            (revision_id, itinerary_id, owner_user_id),
        )
        row = cur.fetchone()
        if not row:
            raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
        if row[0] != "confirmed":
            raise ServiceError("VALIDATION_ERROR", "Only confirmed revisions can be exported")
        export_id = uuid4()
        cur.execute(
            """insert into exports (id, owner_user_id, revision_id, format, status, expires_at)
               values (%s, %s, %s, %s, 'queued', now() + make_interval(days => %s))""",
            (export_id, owner_user_id, revision_id, fmt, EXPORT_TTL.days),
        )
    return str(export_id)


def list_exports(owner_user_id: str, itinerary_id: str) -> list[dict] | None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select 1 from itineraries
               where id = %s and owner_user_id = %s and deleted_at is null""",
            (itinerary_id, owner_user_id),
        )
        if not cur.fetchone():
            return None
        cur.execute(
            """update exports set status = 'expired'
               where owner_user_id = %s and status = 'ready' and expires_at < now()""",
            (owner_user_id,),
        )
        cur.execute(
            """select e.id, e.revision_id, e.format, e.status, e.expires_at
               from exports e
               join revisions r on r.id = e.revision_id
               where r.itinerary_id = %s and e.owner_user_id = %s
               order by e.created_at desc""",
            (itinerary_id, owner_user_id),
        )
        rows = cur.fetchall()
    return [
        {
            "export_id": str(row[0]),
            "revision_id": str(row[1]),
            "format": row[2],
            "status": row[3],
            "expires_at": row[4].isoformat(),
            "download_url": f"/api/v1/exports/{row[0]}/download" if row[3] == "ready" else None,
        }
        for row in rows
    ]


def get_export_for_download(owner_user_id: str, export_id: str) -> dict | None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select e.id, e.format, e.status, e.storage_key, e.expires_at
               from exports e
               join itineraries i on i.id = (select itinerary_id from revisions where id = e.revision_id)
               where e.id = %s and e.owner_user_id = %s and i.deleted_at is null""",
            (export_id, owner_user_id),
        )
        row = cur.fetchone()
    if not row:
        return None
    if row[2] == "ready" and row[4] < datetime.now(timezone.utc):
        return {"status": "expired", "format": row[1], "storage_key": row[3]}
    return {"status": row[2], "format": row[1], "storage_key": row[3]}


def mark_export_ready(export_id: str, storage_key: str, *, job_id: str | None = None, attempt: int = 1) -> None:
    with _connect() as conn, conn.cursor() as cur:
        if job_id is not None:
            job_store.commit_result(cur, job_id, export_id, attempt)
        cur.execute(
            """update exports e set status = 'ready', storage_key = %s, expires_at = now() + %s
               from revisions r join itineraries i on i.id = r.itinerary_id
               where e.id = %s and e.revision_id = r.id and i.deleted_at is null
                 and e.status in ('queued', 'running')""",
            (storage_key, EXPORT_TTL, export_id),
        )
        if not cur.rowcount:
            raise ServiceError("RESOURCE_NOT_FOUND", "Active export not found")


def load_revision_full(owner_user_id: str, itinerary_id: str, revision_id: str) -> dict:
    """导出与版本详情共用地点、证据和历史异常的展示校验。"""
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select title, city_code from itineraries
               where id = %s and owner_user_id = %s and deleted_at is null""",
            (itinerary_id, owner_user_id),
        )
        row = cur.fetchone()
    if row is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    revision = itinerary_store.get_revision(owner_user_id, itinerary_id, revision_id)
    if revision is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    title, city_code = row
    activities = [
        (day["day_index"], item["order_index"], item["kind"], item["title"],
         time.fromisoformat(item["start_time"]) if item["start_time"] else None,
         time.fromisoformat(item["end_time"]) if item["end_time"] else None,
         item["duration_min"], item["transport_note"])
        for day in revision["days"] for item in day["activities"]
    ]
    budget = sorted(
        (item["day_index"], item["category"], item["amount_fen"], item["basis"])
        for item in revision["budget"]["items"]
    )
    return {
        "id": revision["id"],
        "revision_no": revision["revision_no"],
        "status": revision["status"],
        "title": title,
        "city_code": city_code,
        "request": TripRequest.model_validate(revision["request"]),
        "activities": activities,
        "budget": budget,
        "evidence": [(item["source_type"], item) for item in revision["evidence"]],
        "warnings": revision["warnings"],
    }
