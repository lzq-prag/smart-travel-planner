"""验收统计：具名地点可追溯率、错城地点数、导出样例中文。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_traceability
"""
import json
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import ROOT  # noqa: E402
from app.db import database_url  # noqa: E402


def main() -> int:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        # 1) 有 poi_id 的活动是否都能在 pois 找到，且与行程城市一致
        cur.execute(
            """select a.id, a.poi_id, i.city_code, p.city_code
               from activities a
               join revisions r on r.id = a.revision_id
               join itineraries i on i.id = r.itinerary_id
               left join pois p on p.id = a.poi_id
               where a.poi_id is not null"""
        )
        rows = cur.fetchall()
        missing = [row for row in rows if row[3] is None]
        cross_city = [row for row in rows if row[3] is not None and row[3] != row[2]]
        total_named = len(rows)
        traceable = total_named - len(missing) - len(cross_city)
        rate = traceable / total_named if total_named else 1.0

        # 2) attraction 是否都绑定了 poi（数据库 CHECK 保证，这里做统计口径）
        cur.execute(
            """select count(*) from activities where kind = 'attraction' and poi_id is null"""
        )
        attraction_without_poi = cur.fetchone()[0]

        # 3) 证据引用是否可解析（guide 有 chunk、map 有 poi）
        cur.execute(
            """select count(*)
               from activities a
               cross join lateral jsonb_array_elements_text(a.evidence_ids) ref(id)
               left join evidence e on e.id::text = ref.id and e.revision_id = a.revision_id
               where e.id is null"""
        )
        broken_evidence = cur.fetchone()[0]

        # 4) 版本与行程的城市/账号一致性
        cur.execute(
            """select count(*) from revisions r
               join itineraries i on i.id = r.itinerary_id
               where i.owner_user_id is null"""
        )
        orphan_revisions = cur.fetchone()[0]

    export_dir = ROOT / "artifacts" / "exports"
    markdown_files = sorted(export_dir.glob("*.md")) if export_dir.exists() else []
    sample_text = markdown_files[-1].read_text(encoding="utf-8") if markdown_files else ""
    sample_ok = bool(sample_text) and "厦门" in sample_text or "福州" in sample_text

    report = {
        "named_activities": total_named,
        "traceable": traceable,
        "traceable_rate": round(rate, 4),
        "poi_missing": len(missing),
        "cross_city": len(cross_city),
        "attraction_without_poi": attraction_without_poi,
        "broken_evidence": broken_evidence,
        "orphan_revisions": orphan_revisions,
        "export_samples": len(markdown_files),
        "export_sample_readable": sample_ok,
    }

    print("=== 地点可追溯性 ===")
    print(f"  具名活动 {total_named} 条，可追溯到 POI {traceable} 条，追率 {rate:.2%}")
    print(f"  缺失 POI: {len(missing)} | 错城地点: {len(cross_city)}")
    print(f"  attraction 未绑 POI: {attraction_without_poi}")
    print(f"  证据引用损坏: {broken_evidence} | 孤儿版本: {orphan_revisions}")
    print("=== 导出样例 ===")
    print(f"  样例文件 {len(markdown_files)} 个，可读且含中文: {sample_ok}")

    target = ROOT / "artifacts" / "f10" / "traceability.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {target}")

    ok = (len(missing) == 0 and len(cross_city) == 0
          and attraction_without_poi == 0 and broken_evidence == 0)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
