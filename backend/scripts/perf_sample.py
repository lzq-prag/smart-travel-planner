"""性能抽测：生成与编辑的端到端耗时（含 Worker 执行）。

用法（backend 目录）：
    ..\\.venv\\Scripts\\python.exe -m scripts.perf_sample --generate 3 --edit 2

注意：每次生成/编辑都是一次真实模型调用（约 15—45 秒、产生费用）。
验收口径要求 ≥20 次，本脚本默认只抽 5 次，属于抽样而非全量验收。
"""
import argparse
import asyncio
import json
import statistics
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from scripts.http_checks import register_and_login

from app import auth_store  # noqa: E402
from app.config import ROOT  # noqa: E402
from app.main import app  # noqa: E402
from app.worker import Worker  # noqa: E402

REQUEST = {
    "city_code": "350200", "start_date": "2026-12-12", "days": 2, "people": 2, "budget_fen": 300000,
    "currency": "CNY", "excluded_costs": ["intercity_transport"],
    "preferences": ["历史街区", "当地美食"], "pace": "relaxed", "notes": "不含往返车票",
}


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(round(0.95 * (len(ordered) - 1)))))]


def summarize(name: str, values: list[float]) -> dict:
    if not values:
        return {"name": name, "count": 0}
    return {
        "name": name,
        "count": len(values),
        "p50_s": round(statistics.median(values), 1),
        "p95_s": round(p95(values), 1),
        "max_s": round(max(values), 1),
    }


def write_report(path: str, generate_times: list[float], edit_times: list[float]) -> Path:
    enough = len(generate_times) >= 20 and len(edit_times) >= 20
    report = {
        "generate": summarize("generate", generate_times),
        "edit": summarize("edit", edit_times),
        "targets": {"generate_p95_s": 60, "edit_p95_s": 30},
        "note": ("样本量满足验收要求的 ≥20 次有效请求" if enough
                 else "抽样结果，未达到验收要求的 ≥20 次有效请求"),
        "samples": {"generate": generate_times, "edit": edit_times},
    }
    target = Path(path)
    if not target.is_absolute():
        target = ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--generate", type=int, default=3)
    parser.add_argument("--edit", type=int, default=2)
    parser.add_argument("--json", default="artifacts/f10/perf.json")
    parser.add_argument("--resume", action="store_true", help="沿用已写入的样本继续补齐数量")
    args = parser.parse_args()

    username = f"perf_{uuid.uuid4().hex[:8]}"
    client = TestClient(app, headers={"Origin": "http://testserver"})
    if register_and_login(client, json={"username": username, "password": "demo-password-1"}).status_code != 201:
        print("注册失败")
        return 1
    token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
    headers = {"X-CSRF-Token": token}

    generate_times: list[float] = []
    edit_times: list[float] = []
    if args.resume:
        existing = Path(args.json)
        if not existing.is_absolute():
            existing = ROOT / existing
        if existing.exists():
            samples = json.loads(existing.read_text(encoding="utf-8")).get("samples", {})
            generate_times = list(samples.get("generate", []))
            edit_times = list(samples.get("edit", []))
            print(f"沿用已有样本：生成 {len(generate_times)} 次、编辑 {len(edit_times)} 次")
    runner = Worker(poll_seconds=0)
    last_result: dict | None = None

    print(f"=== 生成 {args.generate} 次 ===")
    aborted = False
    for _ in range(max(0, args.generate - len(generate_times))):
        index = len(generate_times)
        for attempt in range(3):
            started = time.perf_counter()
            created = client.post(
                "/api/v1/itineraries/generate",
                json={"request": REQUEST},
                headers={**headers, "Idempotency-Key": f"perf-gen-{uuid.uuid4().hex[:8]}"},
            )
            if created.status_code != 202:
                print("提交失败", created.status_code, created.text[:200])
                aborted = True
                break
            job_id = created.json()["data"]["job_id"]
            asyncio.run(runner.run_once())
            job = client.get(f"/api/v1/jobs/{job_id}").json()["data"]
            elapsed = round(time.perf_counter() - started, 1)
            print(f"  #{index + 1}: {job['status']} 耗时 {elapsed}s")
            if job["status"] == "succeeded":
                generate_times.append(elapsed)
                last_result = job.get("result")
                write_report(args.json, generate_times, edit_times)
                break
            print("  失败原因", job.get("error"))
            if attempt < 2:
                print("  重试该样本")
                time.sleep(5)
                continue
            aborted = True
            break
        if aborted:
            break

    print(f"\n=== 编辑 {args.edit} 次 ===")
    if aborted:
        print("  生成中断，跳过编辑")
    else:
        confirmed = client.get("/api/v1/itineraries").json()["data"]["items"]
        if not confirmed and last_result is None:
            # 续跑时本轮没有生成样本，单独生成一份基线（不计入样本）
            print("  创建编辑基线行程")
            for _ in range(3):
                created = client.post(
                    "/api/v1/itineraries/generate",
                    json={"request": REQUEST},
                    headers={**headers, "Idempotency-Key": f"perf-base-{uuid.uuid4().hex[:8]}"},
                )
                if created.status_code != 202:
                    break
                job_id = created.json()["data"]["job_id"]
                asyncio.run(runner.run_once())
                job = client.get(f"/api/v1/jobs/{job_id}").json()["data"]
                if job["status"] == "succeeded":
                    last_result = job.get("result")
                    break
                time.sleep(5)
        if not confirmed and last_result:
            # 刚生成的行程是 draft，先确认一次，才有可编辑的基线版本
            confirmed_response = client.post(
                f"/api/v1/itineraries/{last_result['itinerary_id']}/revisions/"
                f"{last_result['revision_id']}/confirm",
                json={"expected_current_revision_id": None},
                headers=headers,
            )
            print("  确认基线版本 →", confirmed_response.status_code)
            confirmed = client.get("/api/v1/itineraries").json()["data"]["items"]

        if not confirmed:
            print("  没有可编辑的已确认行程，跳过")
        else:
            itinerary = confirmed[0]
            for _ in range(max(0, args.edit - len(edit_times))):
                index = len(edit_times)
                for attempt in range(3):
                    started = time.perf_counter()
                    created = client.post(
                        f"/api/v1/itineraries/{itinerary['id']}/edits",
                        json={"base_revision_id": itinerary["current_revision_id"],
                              "instruction": "第二天安排轻松一些，下午留出休息时间",
                              "scope": {"day_index": 2}},
                        headers={**headers, "Idempotency-Key": f"perf-edit-{uuid.uuid4().hex[:8]}"},
                    )
                    if created.status_code != 202:
                        print("  提交失败", created.status_code, created.text[:200])
                        aborted = True
                        break
                    job_id = created.json()["data"]["job_id"]
                    asyncio.run(runner.run_once())
                    job = client.get(f"/api/v1/jobs/{job_id}").json()["data"]
                    elapsed = round(time.perf_counter() - started, 1)
                    print(f"  #{index + 1}: {job['status']} 耗时 {elapsed}s")
                    if job["status"] == "succeeded":
                        edit_times.append(elapsed)
                        write_report(args.json, generate_times, edit_times)
                        break
                    print("  失败原因", job.get("error"))
                    if attempt < 2:
                        print("  重试该样本")
                        time.sleep(5)
                        continue
                    aborted = True
                    break
                if aborted:
                    break

    target = write_report(args.json, generate_times, edit_times)
    report = json.loads(target.read_text(encoding="utf-8"))
    print("\n=== 汇总 ===")
    for key in ("generate", "edit"):
        item = report[key]
        if item.get("count"):
            print(f"  {key}: {item['count']} 次  p50={item['p50_s']}s  p95={item['p95_s']}s  max={item['max_s']}s")
        else:
            print(f"  {key}: 无样本")
    print(f"已写入 {target}")

    auth_store.delete_user(username)
    print(f"已清理测试账号 {username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
