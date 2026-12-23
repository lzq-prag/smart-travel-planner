"""清理测试账号残留（默认只预览，加 --apply 才删除）。

保留真实账号与 qa_* 手工验证账号；只删除脚本生成的测试账号。
删除用户会级联清理其 itinerary / revision / activity / job / export。
"""
import argparse
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import database_url  # noqa: E402

PREFIXES = ("itiner_", "edit_", "cd_", "gen_", "perf_", "parse_", "retrieval_",
            "weather_", "smoke_", "job_", "exp_", "dbg_", "rev_")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select id, username, created_at from users order by created_at")
        users = cur.fetchall()
        targets = [row for row in users if any(row[1].startswith(p) for p in PREFIXES)]
        keep = [row for row in users if row not in targets]

        print(f"账号总数 {len(users)}：将清理 {len(targets)} 个测试账号，保留 {len(keep)} 个")
        for row in keep:
            print(f"  保留 {row[1]}（{row[2]:%Y-%m-%d %H:%M}）")
        for row in targets:
            cur.execute("select count(*) from itineraries where owner_user_id = %s", (row[0],))
            itineraries = cur.fetchone()[0]
            print(f"  清理 {row[1]}（行程 {itineraries} 条）")

        if not args.apply:
            print("\n预览模式，未删除。加 --apply 执行。")
            return 0

        cur.execute(
            "delete from users where id = any(%s)",
            ([row[0] for row in targets],),
        )
        print(f"\n已删除 {cur.rowcount} 个测试账号（级联清理完成）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
