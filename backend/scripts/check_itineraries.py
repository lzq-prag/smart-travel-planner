"""A 档行程读取自检：插入临时数据 → 走真实接口 → 断言 → 删除用户级联清理。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_itineraries

覆盖：列表只含本人且未删除；详情归属隔离（他人 404）；版本列表 is_current；
版本详情 days/budget/evidence 聚合。清理依赖 users→itineraries 的 ON DELETE CASCADE。
"""
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from scripts.http_checks import register_and_login

from app import auth_store  # noqa: E402
from app.config import ROOT  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas import TripRequest  # noqa: E402


def insert_fixture(dsn, owner_id: str) -> tuple[str, str]:
    itinerary_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    request = TripRequest(
        city_code="350200", start_date=None, days=2, people=2, budget_fen=300000,
        preferences=["历史街区"], notes="",
    )
    snapshot = json.dumps(request.model_dump(mode="json"), ensure_ascii=False)

    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            """insert into itineraries (id, owner_user_id, title, city_code, status)
               values (%s, %s, '厦门两日', '350200', 'confirmed')""",
            (itinerary_id, owner_id),
        )
        cur.execute(
            """insert into revisions (id, itinerary_id, revision_no, status, request_snapshot, summary, total_fen, warnings)
               values (%s, %s, 1, 'confirmed', %s::jsonb, '', 90000, '[]'::jsonb)""",
            (revision_id, itinerary_id, snapshot),
        )
        cur.execute(
            "update itineraries set current_revision_id = %s where id = %s",
            (revision_id, itinerary_id),
        )
        # attraction 要求 poi_id 非空且引用 pois；guide 证据要求 chunk_id 引用 chunks。复用真实数据。
        cur.execute("select id, name from pois where city_code = %s order by name, id limit 1",
                    (request.city_code,))
        poi_row = cur.fetchone()
        cur.execute("select id from chunks where city_code = '350200' limit 1")
        chunk_row = cur.fetchone()
        if not poi_row or not chunk_row:
            raise RuntimeError("联调需要一个厦门地点和攻略片段")
        poi_id, place_name = poi_row
        chunk_id = chunk_row[0]
        evidence_id = uuid.uuid4()
        # 第 1 天两个活动，第 2 天一个活动
        acts = [
            (uuid.uuid4(), revision_id, "a1", 1, 1, "attraction", place_name, poi_id,
             "09:00", "11:00", 120, json.dumps([str(evidence_id)])),
            (uuid.uuid4(), revision_id, "a2", 1, 2, "meal", "午餐", None, "12:00", "13:00", 60, '[]'),
            (uuid.uuid4(), revision_id, "a3", 2, 1, "attraction", place_name, poi_id, "09:30", "11:30", 120, '[]'),
        ]
        for act in acts:
            cur.execute(
                """insert into activities (id, revision_id, activity_key, day_index, order_index,
                                            kind, title, poi_id, start_time, end_time, duration_min, evidence_ids)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)""",
                act,
            )
        cur.execute(
            """insert into budget_items (id, revision_id, day_index, category, amount_fen, basis)
               values (%s, %s, 1, 'food', 40000, '两顿'), (%s, %s, 2, 'ticket', 50000, '门票')""",
            (uuid.uuid4(), revision_id, uuid.uuid4(), revision_id),
        )
        cur.execute(
            """insert into evidence (id, revision_id, source_type, chunk_id, snapshot, fetched_at)
               values (%s, %s, 'guide', %s, %s::jsonb, now())""",
            (evidence_id, revision_id, chunk_id, json.dumps({"title": "厦门攻略片段"})),
        )
    return str(itinerary_id), str(revision_id)


def main() -> int:
    dsn = dotenv_values(ROOT / ".env")["DATABASE_URL"]
    client = TestClient(app, headers={"Origin": "http://testserver"})
    username = f"itiner_{uuid.uuid4().hex[:8]}"

    registered = register_and_login(client, json={"username": username, "password": "demo-password-1"})
    if registered.status_code != 201:
        print("注册失败", registered.status_code, registered.text[:200])
        return 1
    owner_id = registered.json()["data"]["user_id"]

    itinerary_id, revision_id = insert_fixture(dsn, owner_id)
    print("已插入临时行程", itinerary_id[:8], "版本", revision_id[:8])

    # 1. 列表：应含 1 条
    listed = client.get("/api/v1/itineraries")
    items = listed.json()["data"]["items"]
    print(f"GET /itineraries → {listed.status_code}, {len(items)} 条")
    assert listed.status_code == 200 and len(items) == 1

    # 2. 详情
    detail = client.get(f"/api/v1/itineraries/{itinerary_id}")
    print("GET /itineraries/{id} →", detail.status_code)
    assert detail.status_code == 200
    assert detail.json()["data"]["request"]["city_code"] == "350200"

    # 3. 用独立的浏览器会话验证他人访问应 404。
    other = f"peer_{uuid.uuid4().hex[:6]}"
    with TestClient(app, headers={"Origin": "http://testserver"}) as peer:
        assert register_and_login(peer, json={"username": other, "password": "demo-password-1"}).status_code == 201
        try:
            other_detail = peer.get(f"/api/v1/itineraries/{itinerary_id}")
            print("他人访问 →", other_detail.status_code, other_detail.json()["error"]["code"])
            assert other_detail.status_code == 404
        finally:
            auth_store.delete_user(other)

    # 4. 版本列表
    revisions = client.get(f"/api/v1/itineraries/{itinerary_id}/revisions")
    rev_items = revisions.json()["data"]["items"]
    print(f"GET .../revisions → {revisions.status_code}, {len(rev_items)} 条, is_current={rev_items[0]['is_current']}")
    assert revisions.status_code == 200 and rev_items[0]["is_current"] is True

    # 5. 版本详情：days=2、budget.total=90000、evidence=1
    rev = client.get(f"/api/v1/itineraries/{itinerary_id}/revisions/{revision_id}")
    body = rev.json()["data"]
    print(
        f"GET .../revisions/{{rid}} → {rev.status_code}, "
        f"days={len(body['days'])}, budget.total={body['budget']['total_fen']}, evidence={len(body['evidence'])}"
    )
    assert rev.status_code == 200
    assert len(body["days"]) == 2
    assert body["budget"]["total_fen"] == 90000
    assert len(body["evidence"]) == 1
    assert body["days"][0]["activities"][0]["start_time"] == "09:00"
    assert body["days"][0]["activities"][0]["place"] is not None, "契约要求绑定 poi_id 时返回地点快照"
    assert len(body["budget"]["items"]) == 2, "契约要求预算返回明细 items"
    assert body["budget"]["items"][0]["amount_fen"] > 0

    auth_store.delete_user(username)  # ON DELETE CASCADE 清理临时行程
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("select count(*) from itineraries where id = %s", (itinerary_id,))
        assert cur.fetchone()[0] == 0
    print(f"已清理测试账号 {username}，临时行程无残留")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
