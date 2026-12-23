"""B 档真实链路自检：提交生成任务 → Worker 执行 → 轮询结果 → 校验版本内容。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_generate
会真实调用一次模型与高德（候选有 10 分钟缓存）；结束删除测试账号，级联清理行程。
"""
import asyncio
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from scripts.http_checks import register_and_login

from app import auth_store  # noqa: E402
from app.main import app  # noqa: E402
from app.worker import Worker  # noqa: E402

REQUEST = {
    "city_code": "350200",
    "start_date": "2026-12-12",
    "days": 2,
    "people": 2,
    "budget_fen": 300000,
    "currency": "CNY",
    "excluded_costs": ["intercity_transport"],
    "preferences": ["历史街区", "当地美食"],
    "pace": "relaxed",
    "notes": "不含往返车票",
}


def main() -> int:
    username = f"gen_{uuid.uuid4().hex[:8]}"
    client = TestClient(app, headers={"Origin": "http://testserver"})

    if register_and_login(client, json={"username": username, "password": "demo-password-1"}).status_code != 201:
        print("注册失败")
        return 1

    token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
    headers = {"X-CSRF-Token": token, "Idempotency-Key": "demo-generate-001"}

    started = time.perf_counter()
    created = client.post("/api/v1/itineraries/generate", json={"request": REQUEST}, headers=headers)
    print(f"POST /itineraries/generate → {created.status_code}")
    if created.status_code != 202:
        print(created.text[:400])
        auth_store.delete_user(username)
        return 1
    job_id = created.json()["data"]["job_id"]

    # 幂等：同键重发应返回同一任务
    again = client.post("/api/v1/itineraries/generate", json={"request": REQUEST}, headers=headers)
    print(f"同键重发 → {again.status_code}, 同一 job: {again.json()['data']['job_id'] == job_id}")
    assert again.json()["data"]["job_id"] == job_id

    # 前台轮询视角：先看一次 running 前的状态
    print("提交后立即查询 →", client.get(f"/api/v1/jobs/{job_id}").json()["data"]["status"])

    worker = Worker(poll_seconds=0)
    print(f"Worker 清扫遗留: {worker.sweep()}")
    processed = asyncio.run(worker.run_once())
    print("Worker 处理任务:", processed)

    detail = client.get(f"/api/v1/jobs/{job_id}").json()["data"]
    print(
        f"GET /jobs/{job_id[:8]}… → status={detail['status']}, stage={detail['stage']}, "
        f"hint={detail['progress_hint']}, 耗时={round(time.perf_counter() - started, 1)}s"
    )
    if detail["status"] != "succeeded":
        print("任务失败:", detail["error"])
        auth_store.delete_user(username)
        return 1

    revision_id = detail["result"]["revision_id"]
    itinerary_id = detail["result"]["itinerary_id"]
    revision = client.get(f"/api/v1/itineraries/{itinerary_id}/revisions/{revision_id}").json()["data"]
    total = revision["budget"]["total_fen"]
    print(
        f"版本 {revision['revision_no']} | 天数={len(revision['days'])} | "
        f"活动={sum(len(d['activities']) for d in revision['days'])} | "
        f"预算合计={total} 分 | 证据={len(revision['evidence'])} 条"
    )
    assert len(revision["days"]) == REQUEST["days"]
    assert total > 0 and total <= REQUEST["budget_fen"] * 2
    assert len(revision["evidence"]) > 0
    for day in revision["days"]:
        for activity in day["activities"]:
            assert activity["start_time"] is not None or activity["kind"] == "stay"

    auth_store.delete_user(username)
    print(f"已清理测试账号 {username}（行程级联删除）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
