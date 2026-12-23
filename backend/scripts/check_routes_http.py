"""F12 路由接口 HTTP 级自检：鉴权、模式参数、返回形状与降级。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_routes_http
"""
import sys
import uuid
from datetime import time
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

REQUEST = TripRequest(city_code="350100", days=2, people=2, budget_fen=300000,
                      preferences=["历史街区"], notes="")


def insert_fixture(dsn: str, owner_id: str) -> tuple[str, str]:
    itinerary_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("select id from pois where city_code = '350100' order by id limit 3")
        pois = [row[0] for row in cur.fetchall()]
        if len(pois) < 2:
            raise SystemExit("350100 的 POI 不足 2 个，先跑 scripts.check_candidates")
        cur.execute(
            """insert into itineraries (id, owner_user_id, title, city_code, status)
               values (%s, %s, '福州两日', '350100', 'draft')""",
            (itinerary_id, owner_id),
        )
        cur.execute(
            """insert into revisions (id, itinerary_id, revision_no, status, request_snapshot,
                                      summary, total_fen, warnings)
               values (%s, %s, 1, 'candidate', %s, '', 30000, '[]'::jsonb)""",
            (revision_id, itinerary_id, Json(REQUEST.model_dump(mode="json"))),
        )
        for index, poi in enumerate(pois):
            cur.execute(
                """insert into activities (id, revision_id, activity_key, day_index, order_index, kind,
                                           title, poi_id, start_time, end_time, duration_min, evidence_ids)
                   values (%s, %s, %s, 1, %s, 'attraction', %s, %s, %s, %s, 120, '[]'::jsonb)""",
                (uuid.uuid4(), revision_id, f"a{index + 1}", index + 1, f"地点{index + 1}", poi,
                 time(9 + index * 3, 0), time(10 + index * 3, 0)),
            )
    return str(itinerary_id), str(revision_id)


def main() -> int:
    dsn = dotenv_values(ROOT / ".env")["DATABASE_URL"]
    username = f"routes_{uuid.uuid4().hex[:8]}"
    client = TestClient(app, headers={"Origin": "http://testserver"})
    if register_and_login(client, json={"username": username, "password": "demo-password-1"}).status_code != 201:
        print("注册失败")
        return 1
    owner_id = client.get("/api/v1/auth/me").json()["data"]["user_id"]
    token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]

    itinerary_id, revision_id = insert_fixture(dsn, owner_id)
    client.post(
        f"/api/v1/itineraries/{itinerary_id}/revisions/{revision_id}/confirm",
        json={"expected_current_revision_id": None}, headers={"X-CSRF-Token": token},
    )

    base = f"/api/v1/itineraries/{itinerary_id}/revisions/{revision_id}/routes"
    for mode in ("driving", "walking"):
        response = client.get(base + "?mode=" + mode)
        data = response.json()["data"]
        legs = [leg for day in data["days"] for leg in day["legs"]]
        print(f"{mode:8} → HTTP {response.status_code}，段数 {len(legs)}，未解析 {data['unresolved_legs']}")
        for leg in legs:
            print(f"    {leg['from_title']} → {leg['to_title']} {leg['distance_m']}m / {leg['duration_s']}s")
        assert response.status_code == 200 and len(legs) == 2

    bad = client.get(base + "?mode=transit")
    print("transit →", bad.status_code, bad.json()["error"]["code"])
    assert bad.status_code == 422

    anon = TestClient(app).get(base)
    print("未登录 →", anon.status_code, anon.json()["error"]["code"])
    assert anon.status_code == 401

    auth_store.delete_user(username)
    print(f"已清理测试账号 {username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
