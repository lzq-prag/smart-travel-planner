"""F10 规划样例评测：解析样例走真实模型，规划样例做结构与城市一致性校验。

用法（backend 目录）：
    ..\\.venv\\Scripts\\python.exe -m scripts.eval_planning              # 解析 5 条 + 规划 25 条结构校验
    ..\\.venv\\Scripts\\python.exe -m scripts.eval_planning --generate 3 # 额外真实生成 3 条（耗时且计费）

判定口径：
- 解析：四个核心字段是否与 expect 完全一致（None 也算期望值）、missing_fields 集合相等、conflicts 字段集合相等；
- 规划：request 能通过 TripRequest 严格校验、城市存在且与 group 一致、天数人数预算在契约范围内。
"""
import argparse
import asyncio
import json
import sys
from time import perf_counter
from uuid import uuid4
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import ROOT  # noqa: E402
from app import auth_store, itinerary_store, security  # noqa: E402
from app.db import database_url  # noqa: E402
from app.schemas import TripRequest  # noqa: E402
from app.services.planning import parse_requirements  # noqa: E402

CASES_FILE = ROOT / "evaluation" / "planning_cases.jsonl"
CORE_FIELDS = ("city_code", "days", "people", "budget_fen")


def load_cases() -> list[dict]:
    return [json.loads(line) for line in CASES_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]


def city_catalog() -> dict[str, bool]:
    """城市码 → 是否有本地攻略。"""
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            """select c.code,
                      exists(select 1 from documents d where d.city_code = c.code and d.status = 'active')
               from cities c where c.enabled"""
        )
        return {row[0]: bool(row[1]) for row in cur.fetchall()}


async def check_parse(case: dict) -> dict:
    result = await parse_requirements(case["text"])
    parsed = result.value
    fields = parsed.fields
    expected = case["expect"]
    field_ok = {name: getattr(fields, name) == expected["fields"][name] for name in CORE_FIELDS}
    missing_ok = sorted(parsed.missing_fields) == sorted(expected["missing_fields"])
    conflicts_ok = sorted(c.field for c in parsed.conflicts) == sorted(c["field"] for c in expected["conflicts"])
    return {
        "case_id": case["case_id"],
        "kind": "parse",
        "passed": all(field_ok.values()) and missing_ok and conflicts_ok,
        "field_ok": field_ok,
        "missing_ok": missing_ok,
        "conflicts_ok": conflicts_ok,
        "actual": {
            "fields": {name: getattr(fields, name) for name in CORE_FIELDS},
            "missing_fields": list(parsed.missing_fields),
            "conflicts": [c.field for c in parsed.conflicts],
        },
        "expected": expected,
    }


def check_plan(case: dict, catalog: dict[str, bool]) -> dict:
    request = case["request"]
    problems = []
    try:
        TripRequest.model_validate(request)
    except Exception as exc:
        problems.append(f"TripRequest 校验失败: {type(exc).__name__}")
    if request["city_code"] not in catalog:
        problems.append("城市码不在 cities 表")
    group = case.get("group")
    has_guides = catalog.get(request["city_code"], False)
    if group == "local" and not has_guides:
        problems.append("local 样例所在城市没有攻略")
    if group == "no_guide" and has_guides:
        problems.append("no_guide 样例所在城市其实有攻略")
    return {
        "case_id": case["case_id"],
        "kind": "plan",
        "city": case.get("city"),
        "passed": not problems,
        "problems": problems,
        "expected_generatable": case.get("expect", {}).get("generatable"),
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--generate", type=int, default=0, help="额外真实生成前 N 条 plan 样例")
    parser.add_argument("--concurrency", type=int, choices=range(1, 5), default=1, help="并行评测数量")
    parser.add_argument("--resume", action="store_true", help="保留已有通过项，只重跑失败或缺失的样例")
    parser.add_argument("--json", default="artifacts/f10/planning_eval.json")
    args = parser.parse_args()

    cases = load_cases()
    catalog = city_catalog()
    parse_cases = [case for case in cases if case["kind"] == "parse"]
    plan_cases = [case for case in cases if case["kind"] == "plan"]
    target = Path(args.json)
    if not target.is_absolute():
        target = ROOT / target
    previous = json.loads(target.read_text(encoding="utf-8")) if args.resume and target.exists() else {}
    prior_parse = {item["case_id"]: item for item in previous.get("results", [])
                   if item["kind"] == "parse" and item["passed"]}

    print(f"解析样例 {len(parse_cases)} 条，规划样例 {len(plan_cases)} 条")
    results = []

    print("\n=== 解析样例（真实模型）===")
    latest_parse = await asyncio.gather(*(check_parse(case) for case in parse_cases
                                          if case["case_id"] not in prior_parse))
    prior_parse.update({item["case_id"]: item for item in latest_parse})
    for case in parse_cases:
        item = prior_parse[case["case_id"]]
        results.append(item)
        flag = "PASS" if item["passed"] else "FAIL"
        print(f"  [{flag}] {item['case_id']} 字段={item['field_ok']} 缺失={item['missing_ok']} 冲突={item['conflicts_ok']}")
        if not item["passed"]:
            print(f"        实际: {json.dumps(item['actual'], ensure_ascii=False)}")
            print(f"        期望: {json.dumps(item['expected'], ensure_ascii=False)}")

    print("\n=== 规划样例（结构校验）===")
    plan_results = [check_plan(case, catalog) for case in plan_cases]
    results.extend(plan_results)
    failed = [item for item in plan_results if not item["passed"]]
    print(f"  通过 {len(plan_results) - len(failed)}/{len(plan_results)}")
    for item in failed:
        print(f"  [FAIL] {item['case_id']} {item['problems']}")

    generated = []
    if args.generate:
        from app.services.generation import run_generation

        selected = plan_cases[:args.generate]
        existing = {item["case_id"]: item for item in previous.get("generated", []) if item["ok"]}
        pending = [case for case in selected if case["case_id"] not in existing]
        print(f"\n=== 真实生成剩余 {len(pending)} 条，总计 {len(selected)} 条 ===")
        username = f"eval_{uuid4().hex[:12]}"
        owner = auth_store.create_user(username, security.hash_password(uuid4().hex))
        semaphore = asyncio.Semaphore(args.concurrency)

        async def generate_case(case):
            started = None
            try:
                async with semaphore:
                    started = perf_counter()
                    result = await run_generation({"request": case["request"]}, lambda stage: None, owner["id"])
                    revision = await asyncio.to_thread(itinerary_store.get_revision, owner["id"],
                                                       result["itinerary_id"], result["revision_id"])
                activities = [activity for day in revision["days"] for activity in day["activities"]]
                attraction = [activity for activity in activities if activity["kind"] == "attraction"]
                traceable = all(a["place"] and a["place"]["city_code"] == case["request"]["city_code"]
                                and a["evidence_ids"] for a in attraction)
                budget = revision["budget"]
                checks = {"days": len(revision["days"]) == case["request"]["days"],
                          "locations": traceable,
                          "budget": budget["total_fen"] == sum(item["amount_fen"] for item in budget["items"])}
                passed = all(checks.values())
                print(f"  [{'PASS' if passed else 'FAIL'}] {case['case_id']} {checks}")
                return {"case_id": case["case_id"], "ok": passed, "checks": checks,
                        "elapsed_seconds": round(perf_counter() - started, 3)}
            except Exception as exc:
                code = getattr(exc, "code", type(exc).__name__)
                print(f"  [FAIL] {case['case_id']} {code}")
                return {"case_id": case["case_id"], "ok": False, "error": code,
                        "elapsed_seconds": round(perf_counter() - started, 3) if started is not None else None}

        try:
            evaluated = await asyncio.gather(*(generate_case(case) for case in pending))
            existing.update({item["case_id"]: item for item in evaluated})
            generated = [existing[case["case_id"]] for case in selected]
        finally:
            auth_store.delete_user(username)

    parse_passed = sum(1 for item in results if item["kind"] == "parse" and item["passed"])
    payload = {
        "parse": {"total": len(parse_cases), "passed": parse_passed},
        "plan": {"total": len(plan_cases), "passed": len(plan_results) - len(failed)},
        "generated": generated,
        "results": results,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n汇总：解析 {parse_passed}/{len(parse_cases)}，结构 {len(plan_results) - len(failed)}/{len(plan_results)}")
    print(f"已写入 {target}")
    return 0 if parse_passed == len(parse_cases) and not failed and all(item["ok"] for item in generated) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
