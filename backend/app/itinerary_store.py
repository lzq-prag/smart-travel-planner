"""行程与版本的读取（A 档只读接口）。

所有查询都带 owner_user_id 条件；查不到与「不是本人」统一返回 None，路由层一律 404，
避免通过响应差异枚举资源（设计文档 6.4）。
"""
from collections import Counter
from datetime import timedelta

import psycopg

from app.budget_text import clean_warnings
from app.db import database_url
from app.schemas import TripRequest


def _connect():
    return psycopg.connect(database_url())


def _iso(value):
    return value.isoformat() if value is not None else None


def list_itineraries(user_id: str, page: int, page_size: int, city_code=None, date_sort="updated"):
    offset = (page - 1) * page_size
    order = {
        "updated": "i.updated_at desc, i.id",
        "latest": "start_date desc nulls last, i.updated_at desc, i.id",
        "earliest": "start_date asc nulls last, i.updated_at desc, i.id",
    }[date_sort]
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select count(*) from itineraries
               where owner_user_id = %s and deleted_at is null and status = 'confirmed'
                 and (%s::text is null or city_code = %s)""",
            (user_id, city_code, city_code),
        )
        total = cur.fetchone()[0]
        cur.execute(
            f"""select i.id, i.title, i.city_code, i.status, i.current_revision_id, i.updated_at,
                      r.request_snapshot ->> 'start_date' as start_date
               from itineraries i
               left join revisions r on r.id = i.current_revision_id
               where i.owner_user_id = %s and i.deleted_at is null and i.status = 'confirmed'
                 and (%s::text is null or i.city_code = %s)
               order by {order}
               limit %s offset %s""",
            (user_id, city_code, city_code, page_size, offset),
        )
        rows = cur.fetchall()
    items = [
        {
            "id": str(row[0]),
            "title": row[1],
            "city_code": row[2],
            "status": row[3],
            "current_revision_id": str(row[4]) if row[4] else None,
            "updated_at": row[5].isoformat(),
            "start_date": row[6],
        }
        for row in rows
    ]
    return items, total


def get_itinerary(user_id: str, itinerary_id: str):
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select id, title, city_code, status, current_revision_id, created_at, updated_at
               from itineraries
               where id = %s and owner_user_id = %s and deleted_at is null""",
            (itinerary_id, user_id),
        )
        row = cur.fetchone()
        if not row:
            return None
        itinerary_id_uuid, title, city_code, status, current_revision_id, created_at, updated_at = row

        request = None
        if current_revision_id:
            cur.execute("select request_snapshot from revisions where id = %s", (current_revision_id,))
            snapshot = cur.fetchone()
            if snapshot:
                request = TripRequest.model_validate(snapshot[0])

        cur.execute(
            """select id from revisions
               where itinerary_id = %s and status = 'candidate'
               order by revision_no desc limit 1""",
            (itinerary_id_uuid,),
        )
        candidate = cur.fetchone()

    return {
        "id": str(itinerary_id_uuid),
        "title": title,
        "city_code": city_code,
        "status": status,
        "current_revision_id": str(current_revision_id) if current_revision_id else None,
        "latest_candidate_revision_id": str(candidate[0]) if candidate else None,
        "request": request.model_dump(mode="json") if request else None,
        "created_at": created_at.isoformat(),
        "updated_at": updated_at.isoformat(),
    }


def list_revisions(user_id: str, itinerary_id: str, page: int, page_size: int):
    offset = (page - 1) * page_size
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select current_revision_id from itineraries
               where id = %s and owner_user_id = %s and deleted_at is null""",
            (itinerary_id, user_id),
        )
        own = cur.fetchone()
        if own is None:
            return None
        current_id = str(own[0]) if own[0] else None

        cur.execute("select count(*) from revisions where itinerary_id = %s", (itinerary_id,))
        total = cur.fetchone()[0]
        cur.execute(
            """select id, revision_no, status, summary, total_fen, created_at
               from revisions where itinerary_id = %s
               order by revision_no desc limit %s offset %s""",
            (itinerary_id, page_size, offset),
        )
        rows = cur.fetchall()
    items = [
        {
            "id": str(row[0]),
            "revision_no": row[1],
            "status": row[2],
            "summary": row[3],
            "total_fen": row[4],
            "created_at": row[5].isoformat(),
            "is_current": str(row[0]) == current_id,
        }
        for row in rows
    ]
    return items, total


def get_revision(user_id: str, itinerary_id: str, revision_id: str):
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """select 1 from itineraries
               where id = %s and owner_user_id = %s and deleted_at is null""",
            (itinerary_id, user_id),
        )
        if not cur.fetchone():
            return None

        cur.execute(
            """select id, revision_no, parent_revision_id, status, summary,
                      request_snapshot, warnings, created_at, edit_day_index
               from revisions where id = %s and itinerary_id = %s""",
            (revision_id, itinerary_id),
        )
        rev = cur.fetchone()
        if not rev:
            return None
        rev_id, revision_no, parent_revision_id, status, summary, snapshot, warnings, created_at, edit_day = rev
        request = TripRequest.model_validate(snapshot)

        cur.execute(
            """select a.id, a.activity_key, a.day_index, a.order_index, a.kind, a.title, a.poi_id,
                      a.start_time, a.end_time, a.duration_min, a.evidence_ids, a.transport_note,
                      p.id, p.name, p.address, p.city_code, p.lng, p.lat, p.coord_system, p.fetched_at,
                      p.photos, p.id is not null and p.city_code <> i.city_code
               from activities a
               join revisions r on r.id = a.revision_id
               join itineraries i on i.id = r.itinerary_id
               left join pois p on p.id = a.poi_id
               where a.revision_id = %s
               order by a.day_index, a.order_index""",
            (rev_id,),
        )
        activities = cur.fetchall()

        cur.execute(
            """select b.id, b.day_index, b.category, b.amount_fen, b.basis,
                      a.activity_key, b.source_snapshot
               from budget_items b
               left join activities a on a.id = b.activity_id
               where b.revision_id = %s""",
            (rev_id,),
        )
        budget_rows = cur.fetchall()

        cur.execute(
            """select e.id, e.source_type, e.snapshot, e.poi_id, e.fetched_at
               from evidence e join revisions r on r.id = e.revision_id
               join itineraries i on i.id = r.itinerary_id
               left join pois p on p.id = e.poi_id
               where e.revision_id = %s and (e.source_type <> 'map' or p.city_code = i.city_code)""",
            (rev_id,),
        )
        evidence_rows = cur.fetchall()
        edit_diff = None
        if parent_revision_id:
            cur.execute(
                """select input ->> 'day_index', input -> 'locked_activity_keys' from jobs
                   where result_ref = %s and owner_user_id = %s and type = 'edit'
                     and input ->> 'base_revision_id' = %s
                   order by finished_at desc limit 1""",
                (rev_id, user_id, str(parent_revision_id)),
            )
            scope = cur.fetchone()
            if edit_day is None and scope and scope[0] in ("1", "2", "3", "4", "5"):
                edit_day = int(scope[0])
            locked = scope[1] if scope and isinstance(scope[1], list) else []
            edit_diff = _edit_diff(cur, rev_id, parent_revision_id, edit_day, summary, activities,
                                   budget_rows, locked)
            if edit_diff is not None and scope:
                edit_diff["locked_activity_keys"] = locked

    evidence_ids = {str(row[0]) for row in evidence_rows}
    days = _build_days(activities, request.start_date, evidence_ids)
    budget = _build_budget(budget_rows)
    evidence = _build_evidence(evidence_rows)
    warnings = clean_warnings(warnings) if isinstance(warnings, list) else []
    if any(row[21] for row in activities):
        warnings.append("部分历史活动的地点与行程城市不一致，已标为待核验。")
    if any(ref not in evidence_ids for row in activities for ref in row[10] or []):
        warnings.append("部分历史活动的来源引用无法核验，已隐藏相关引用。")

    return {
        "id": str(rev_id),
        "revision_no": revision_no,
        "parent_revision_id": str(parent_revision_id) if parent_revision_id else None,
        "status": status,
        "summary": summary,
        "request": request.model_dump(mode="json"),
        "days": days,
        "budget": budget,
        "evidence": evidence,
        "edit_diff": edit_diff,
        "warnings": warnings,
        "created_at": created_at.isoformat(),
    }


def _edit_diff(cur, revision_id, parent_id, edit_day, summary, activities, budget_rows, locked=()):
    cur.execute(
        """select activity_key, day_index, order_index, kind, title, poi_id, start_time,
                  end_time, duration_min, transport_note
           from activities where revision_id = %s""",
        (parent_id,),
    )
    before = {row[0]: row[1:] for row in cur.fetchall()}
    after = {row[1]: (*row[2:10], row[11]) for row in activities}
    added = sorted(after.keys() - before.keys())
    removed = sorted(before.keys() - after.keys())

    def changed(key):
        old, new = before[key], after[key]
        if key in locked and old[0] == new[0] == edit_day:
            # 锁定项只忽略重新编号，仍展示实际的内容变更。
            return old[2:] != new[2:]
        return old != new

    updated = sorted(key for key in before.keys() & after.keys() if changed(key))
    cur.execute(
        """select b.day_index, b.category, b.amount_fen, b.basis, a.activity_key
           from budget_items b left join activities a on a.id = b.activity_id
           where b.revision_id = %s""",
        (parent_id,),
    )
    old_budget = cur.fetchall()
    new_budget = [row[1:6] for row in budget_rows]
    if edit_day is None:
        # 无历史任务记录时，只推断唯一的变化日。
        days = {after[key][0] for key in added + updated} | {before[key][0] for key in removed + updated}
        old_items, new_items = Counter(old_budget), Counter(new_budget)
        days.update(row[0] for row in (old_items - new_items) | (new_items - old_items))
        if len(days) != 1:
            return None
        edit_day = days.pop()
    return {
        "base_revision_id": str(parent_id), "candidate_revision_id": str(revision_id),
        "day_index": edit_day, "added_activity_keys": added, "removed_activity_keys": removed,
        "updated_activity_keys": updated, "summary": summary,
        "budget_delta_fen": sum(row[2] for row in new_budget) - sum(row[2] for row in old_budget),
    }


def _day_date(start_date, day_index: int):
    if start_date is None:
        return None
    return (start_date + timedelta(days=day_index - 1)).isoformat()


def _time_str(value):
    return value.strftime("%H:%M") if value is not None else None


def _place_of(poi_id, name, address, city_code, lng, lat, coord_system, fetched_at, photos):
    """契约 ActivityView.place：绑定 poi_id 时必须返回地点快照。"""
    if not poi_id:
        return None
    # Normalize both cached and newly fetched Amap photos at the API boundary.
    # Restrict the rewrite to the HTTPS-tested host; leave other providers alone.
    if isinstance(photos, list):
        photos = [
            {**photo, "url": "https://" + photo["url"][len("http://"):]}
            if isinstance(photo, dict) and isinstance(photo.get("url"), str)
            and photo["url"].startswith("http://store.is.autonavi.com/")
            else photo
            for photo in photos
        ]
    return {
        "id": str(poi_id),
        "name": name or "",
        "address": address or "",
        "city_code": city_code,
        "lng": float(lng) if lng is not None else 0.0,
        "lat": float(lat) if lat is not None else 0.0,
        "coord_system": coord_system or "GCJ02",
        "fetched_at": _iso(fetched_at) or "1970-01-01T00:00:00+00:00",
        "photos": photos if isinstance(photos, list) else [],
    }


def _build_days(activities, start_date, available_evidence: set[str] | None = None):
    grouped: dict[int, list] = {}
    for act in activities:
        (aid, activity_key, day_index, order_index, kind, title, poi_id,
         start_time, end_time, duration_min, evidence_ids, transport_note,
         place_id, place_name, place_address, place_city, place_lng, place_lat,
         place_coord, place_fetched_at, place_photos, wrong_city) = act
        if wrong_city:
            title = f"{title}（地点待核验）"
            poi_id = place_id = None
        grouped.setdefault(day_index, []).append(
            {
                "id": str(aid),
                "activity_key": activity_key,
                "order_index": order_index,
                "kind": kind,
                "title": title,
                "poi_id": str(poi_id) if poi_id else None,
                "place": _place_of(place_id, place_name, place_address, place_city,
                                   place_lng, place_lat, place_coord, place_fetched_at, place_photos),
                "start_time": _time_str(start_time),
                "end_time": _time_str(end_time),
                "duration_min": duration_min,
                "evidence_ids": [
                    eid for eid in (evidence_ids if isinstance(evidence_ids, list) else [])
                    if available_evidence is None or eid in available_evidence
                ],
                "transport_note": transport_note,
            }
        )
    return [
        {"day_index": day, "date": _day_date(start_date, day), "activities": items}
        for day, items in sorted(grouped.items())
    ]


def _build_budget(rows):
    by_day: dict[int, int] = {}
    by_category: dict[str, int] = {}
    items = []
    total = 0
    for item_id, day_index, category, amount_fen, basis, activity_key, source_snapshot in rows:
        total += amount_fen
        by_day[day_index] = by_day.get(day_index, 0) + amount_fen
        by_category[category] = by_category.get(category, 0) + amount_fen
        items.append(
            {
                "id": str(item_id),
                "day_index": day_index,
                "activity_key": activity_key,
                "category": category,
                "amount_fen": amount_fen,
                "basis": basis or "",
                "source_snapshot": source_snapshot,
            }
        )
    return {
        "total_fen": total,
        "by_day": [{"day_index": day, "amount_fen": amount} for day, amount in sorted(by_day.items())],
        "by_category": [{"category": category, "amount_fen": amount}
                        for category, amount in sorted(by_category.items())],
        "items": items,
    }


def _build_evidence(rows):
    result = []
    for evidence_id, source_type, snapshot, poi_id, fetched_at in rows:
        snapshot = snapshot or {}
        result.append(
            {
                "id": str(evidence_id),
                "source_type": source_type,
                "title": snapshot.get("title"),
                "snippet": snapshot.get("snippet") or snapshot.get("content"),
                "source_url": snapshot.get("source_url"),
                "poi_id": str(poi_id) if poi_id else None,
                "fetched_at": snapshot.get("fetched_at") or _iso(fetched_at),
            }
        )
    return result
