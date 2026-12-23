"""F12 真实链路自检：用库里已确认的版本算真实路线距离与耗时。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_routes
"""
import asyncio
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import database_url  # noqa: E402
from app.services.routes import build_routes  # noqa: E402


def pick_revision() -> tuple[str, str, str, str]:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            """select i.owner_user_id, i.id, r.id, i.title
               from revisions r
               join itineraries i on i.id = r.itinerary_id
               where r.status = 'confirmed' and i.deleted_at is null
                 and (select count(*) from activities a
                      join pois p on p.id = a.poi_id
                      where a.revision_id = r.id) >= 2
               order by i.created_at desc limit 1"""
        )
        row = cur.fetchone()
    if not row:
        raise SystemExit("没有可用的已确认版本（需要至少两个带 POI 的活动）")
    return str(row[0]), str(row[1]), str(row[2]), row[3]


async def main() -> int:
    owner, itinerary_id, revision_id, title = pick_revision()
    print(f"行程「{title}」 版本 {revision_id[:8]}")

    for mode in ("driving", "walking"):
        data = await build_routes(owner, itinerary_id, revision_id, mode)
        legs = [leg for day in data["days"] for leg in day["legs"]]
        print(f"\n=== {mode} ===")
        print(f"  天数 {len(data['days'])}，可算路段 {len(legs)}，未解析 {data['unresolved_legs']}")
        for day in data["days"]:
            for leg in day["legs"]:
                print(f"  第 {day['day_index']} 天: {leg['from_title']} → {leg['to_title']} "
                      f"{leg['distance_m'] / 1000:.1f} km / {leg['duration_s'] // 60} 分钟")
        if mode == "driving":
            assert legs, "驾车至少要算出一段"
            assert all(leg["distance_m"] > 0 and leg["duration_s"] > 0 for leg in legs)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
