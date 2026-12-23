"""F03 自检：无攻略城市取候选、同城校验、pois 入库。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_candidates
"""
import asyncio
import sys
from pathlib import Path

import psycopg
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import ROOT  # noqa: E402
from app.services.candidates import build_candidates  # noqa: E402

CITIES = [("350500", "泉州市（无攻略）"), ("350100", "福州市（有攻略）")]


async def main() -> int:
    for city_code, label in CITIES:
        places = await build_candidates(city_code)
        print(f"=== {label} ===")
        print(f"候选 {len(places)} 个:")
        for place in places[:6]:
            print(f"  {place.poi_id:14} {place.name[:22]:24} {place.lng:.4f},{place.lat:.4f}")
        print()

    dsn = dotenv_values(ROOT / ".env")["DATABASE_URL"]
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("select city_code, count(*) from pois group by city_code order by city_code")
        print("pois 入库统计:", dict(cur.fetchall()))
        cur.execute("select count(*) from pois")
        print("pois 总数:", cur.fetchone()[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
