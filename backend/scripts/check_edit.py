"""F06 编辑真实链路：确认版本 → 发起按天修改 → Worker 执行 → 校验候选版本。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_edit
消耗一次模型调用（约 30—45 秒）。
"""
import asyncio
import sys
import time
import uuid
from datetime import time as time_of_day
from pathlib import Path

import psycopg
from dotenv import dotenv_values
from psycopg.types.json import Json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from scripts.http_checks import register_and_login

from app import auth_store  # noqa: E402
from app.config import ROOT  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas import TripRequest  # noqa: E402
from app.worker import Worker  # noqa: E402

REQUEST = TripRequest(city_code="350200", days=2, people=2, budget_fen=300000,
                      preferences=["历史街区"], notes="")


def ensure_xiamen_poi(cur) -> str:
    """编辑校验按同城过滤 POI，fixture 必须用厦门的 POI；没有就临时插一个。"""
    cur.execute("select id from pois where city_code = '350200' limit 1")
    row = cur.fetchone()
    if row:
        return str(row[0])
    poi_id = uuid.uuid4()
    cur.execute(
        """insert into pois (id, provider, provider_poi_id, city_code, name, address, lng, lat,
                             coord_system, fetched_at)
           values (%s, 'fixture', %s, '350200', '鼓浪屿', '思明区', 118.06, 24.44, 'GCJ02', now())""",
        (poi_id, f"fixture-{poi_id}"),
    )
    return str(poi_id)


def insert_fixture(dsn: str, owner_id: str) -> tuple[str, str]:
    itinerary_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        poi_id = ensure_xiamen_poi(cur)
        cur.execute(
            """insert into itineraries (id, owner_user_id, title, city_code, status)
               values (%s, %s, '厦门两日', '350200', 'draft')""",
            (itinerary_id, owner_id),
        )
        cur.execute(
            """insert into revisions (id, itinerary_id, revision_no, status, request_snapshot,
                                      summary, total_fen, warnings)
               values (%s, %s, 1, 'candidate', %s, '', 50000, '[]'::jsonb)""",
            (revision_id, itinerary_id, Json(REQUEST.model_dump(mode="json"))),
        )
        activities = [
            (uuid.uuid4(), "a1", 1, 1, "attraction", "鼓浪屿", poi_id, time_of_day(9, 0), time_of_day(11, 30), 150),
            (uuid.uuid4(), "a2", 1, 2, "meal", "午餐", None, time_of_day(12, 0), time_of_day(13, 0), 60),
            (uuid.uuid4(), "a3", 2, 1, "attraction", "南普陀寺", poi_id, time_of_day(9, 30), time_of_day(11, 0), 90),
        ]
        for act in activities:
            cur.execute(
                """insert into activities (id, revision_id, activity_key, day_index, order_index, kind,
                                           title, poi_id, start_time, end_time, duration_min, evidence_ids)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, '[]'::jsonb)""",
                (act[0], revision_id, act[1], act[2], act[3], act[4], act[5], act[6],
                 act[7], act[8], act[9]),
            )
        cur.execute(
            """insert into budget_items (id, revision_id, day_index, category, amount_fen, basis)
               values (%s, %s, 1, 'ticket', 50000, '门票 2 人')""",
            (uuid.uuid4(), revision_id),
        )
    return str(itinerary_id), str(revision_id)


def main() -> int:
    dsn = dotenv_values(ROOT / ".env")["DATABASE_URL"]
    username = f"edit_{uuid.uuid4().hex[:8]}"
    client = TestClient(app, headers={"Origin": "http://testserver"})
    if register_and_login(client, json={"username": username, "password": "demo-password-1"}).status_code != 201:
        print("注册失败")
        return 1
    owner_id = client.get("/api/v1/auth/me").json()["data"]["user_id"]
    token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
    headers = {"X-CSRF-Token": token}

    itinerary_id, revision_id = insert_fixture(dsn, owner_id)
    confirmed = client.post(
        f"/api/v1/itineraries/{itinerary_id}/revisions/{revision_id}/confirm",
        json={"expected_current_revision_id": None}, headers=headers,
    )
    print("确认基线版本 →", confirmed.status_code)

    started = time.perf_counter()
    created = client.post(
        f"/api/v1/itineraries/{itinerary_id}/edits",
        json={"base_revision_id": revision_id,
              "instruction": "第一天改成室内活动，减少步行，午餐换成当地小吃",
              "scope": {"day_index": 1}},
        headers={**headers, "Idempotency-Key": f"edit-{uuid.uuid4().hex[:8]}"},
    )
    print("提交修改 →", created.status_code)
    if created.status_code != 202:
        print(created.text[:300])
        auth_store.delete_user(username)
        return 1
    job_id = created.json()["data"]["job_id"]

    processed = asyncio.run(Worker(poll_seconds=0).run_once())
    job = client.get(f"/api/v1/jobs/{job_id}").json()["data"]
    print(f"Worker 处理={processed} 状态={job['status']} stage={job['stage']} "
          f"耗时={round(time.perf_counter() - started, 1)}s")
    if job["status"] != "succeeded":
        print("失败:", job["error"])
        auth_store.delete_user(username)
        return 1

    new_revision_id = job["result"]["revision_id"]
    revisions = client.get(f"/api/v1/itineraries/{itinerary_id}/revisions").json()["data"]["items"]
    print(f"版本数={len(revisions)}，当前版本仍是基线: {revisions[0]['id'] == revision_id if revisions else False}")
    for item in revisions:
        print(f"  版本 {item['revision_no']} status={item['status']} is_current={item['is_current']} "
              f"total={item['total_fen']} 分")

    detail = client.get(f"/api/v1/itineraries/{itinerary_id}/revisions/{new_revision_id}").json()["data"]
    print(f"候选版本: 父版本={detail['parent_revision_id'] == revision_id} "
          f"天数={len(detail['days'])} 活动={sum(len(d['activities']) for d in detail['days'])} "
          f"预算={detail['budget']['total_fen']} 分 摘要={detail['summary'][:40]}")
    assert detail["parent_revision_id"] == revision_id
    assert len(detail["days"]) == REQUEST.days
    assert detail["budget"]["total_fen"] > 0

    # 放弃候选后回到只有基线版本
    discarded = client.delete(f"/api/v1/itineraries/{itinerary_id}/revisions/{new_revision_id}", headers=headers)
    print("放弃候选 →", discarded.status_code)
    assert discarded.status_code == 204
    after = client.get(f"/api/v1/itineraries/{itinerary_id}/revisions").json()["data"]["items"]
    current = next((item for item in after if item["is_current"]), None)
    unchanged = bool(current) and current["id"] == revision_id
    print("放弃后版本数:", len(after), "| 当前版本仍为基线:", unchanged)
    assert unchanged, "放弃候选后当前版本必须仍是基线版本"

    auth_store.delete_user(username)
    print(f"已清理测试账号 {username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
