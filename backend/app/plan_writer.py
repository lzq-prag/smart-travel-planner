"""把 Plan 写成 revision 的明细（活动、预算、证据），生成与修改共用。"""
from uuid import uuid4

from psycopg.types.json import Json

from app.errors import ServiceError
from app.schemas import Plan, TripRequest
from app.services.price_catalog import _eligible


def write_plan(cur, revision_id: str, plan: Plan, evidence: dict, request: TripRequest | None = None) -> int:
    """写入 evidence / activities / budget_items，返回预算合计（分）。

    证据行使用「每版本独立」的 uuid 作主键：chunk / poi 的 id 是全局唯一的，
    直接复用会与其它版本撞主键，`on conflict do nothing` 之后本版本拿不到证据行，
    活动里的引用就成了悬空引用。所以先建证据、把活动引用重映射到新 id，再写活动。
    """
    poi_ids = {activity.poi_id for activity in plan.activities if activity.poi_id}
    if poi_ids:
        cur.execute(
            """select p.id from pois p join itineraries i on i.city_code = p.city_code
               join revisions r on r.itinerary_id = i.id
               where r.id = %s and p.id = any(%s::uuid[])""",
            (revision_id, sorted(poi_ids)),
        )
        if {str(row[0]) for row in cur.fetchall()} != poi_ids:
            raise ServiceError("INVALID_PLAN", "Plan references an unknown or cross-city POI")

    references = {
        activity.activity_key: list(dict.fromkeys([
            *activity.evidence_ids,
            *([activity.poi_id] if activity.poi_id in evidence else []),
        ]))
        for activity in plan.activities
    }
    referenced = sorted({eid for ids in references.values() for eid in ids}
                        | {eid for eid, meta in evidence.items() if meta["source_type"] == "web"})
    mapping: dict[str, str] = {}
    for old_id in referenced:
        meta = evidence.get(old_id)
        if not meta:
            continue
        new_id = uuid4()
        source_type = meta["source_type"]
        # 新召回的 chunk/poi 直接用键作引用；来自基线证据快照的键是 evidence.id，
        # 必须换成快照里保存的原始引用，否则外键会指向不存在的 chunk/poi。
        chunk_ref = meta.get("chunk_id") if source_type == "guide" else None
        poi_ref = meta.get("poi_id") if source_type == "map" else None
        if source_type == "guide":
            chunk_ref = chunk_ref or old_id
        elif source_type == "map":
            poi_ref = poi_ref or old_id
        cur.execute(
            """insert into evidence (id, revision_id, chunk_id, poi_id, source_type, snapshot, fetched_at)
               values (%s, %s, %s, %s, %s, %s, now())""",
            (
                new_id,
                revision_id,
                chunk_ref,
                poi_ref,
                source_type,
                Json(meta),
            ),
        )
        mapping[old_id] = str(new_id)

    total_fen = sum(item.amount_fen for item in plan.budget_items)
    activity_ids = {}
    for activity in plan.activities:
        activity_id = uuid4()
        activity_ids[activity.activity_key] = activity_id
        cur.execute(
            """insert into activities (id, revision_id, activity_key, day_index, order_index,
                                        kind, title, poi_id, start_time, end_time, duration_min,
                                        evidence_ids, transport_note)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                activity_id,
                revision_id,
                activity.activity_key,
                activity.day_index,
                activity.order_index,
                activity.kind,
                activity.title,
                activity.poi_id,
                activity.start_time,
                activity.end_time,
                activity.duration_min,
                Json([mapping[eid] for eid in references[activity.activity_key] if eid in mapping]),
                activity.transport_note,
            ),
        )
    activities_by_key = {activity.activity_key: activity for activity in plan.activities}
    for item in plan.budget_items:
        activity = activities_by_key.get(item.activity_key)
        snapshots = [evidence.get(ref, {}).get("price_quote") for ref in activity.evidence_ids] if activity else []
        snapshot = next((q for q in snapshots if q and q["poi_id"] == activity.poi_id and
                         q["category"] == item.category and q["total_fen"] == item.amount_fen and
                         (request is None or _eligible(q, activity, request))), None)
        basis = item.basis
        if item.amount_fen > 0 and not snapshot and any(meta["source_type"] == "web" for meta in evidence.values()):
            basis = "预算参考（非实时报价）：" + basis if not basis.startswith("预算参考（非实时报价）：") else basis
        cur.execute(
            """insert into budget_items (id, revision_id, activity_id, day_index, category, amount_fen, basis, source_snapshot)
               values (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (uuid4(), revision_id, activity_ids.get(item.activity_key), item.day_index,
             item.category, item.amount_fen, basis, Json(snapshot) if snapshot else None),
        )
    return total_fen
