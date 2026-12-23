"""验证证据主键修复：真实生成一条行程后检查该版本是否还有悬空证据引用。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_evidence_refs
消耗一次模型调用（约 40 秒）。
"""
import asyncio
import sys
import uuid
from pathlib import Path

import psycopg
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from scripts.http_checks import register_and_login

from app import auth_store  # noqa: E402
from app.config import ROOT  # noqa: E402
from app.main import app  # noqa: E402
from app.worker import Worker  # noqa: E402

REQUEST = {
    "city_code": "350200", "start_date": "2026-12-20", "days": 2, "people": 2, "budget_fen": 300000,
    "currency": "CNY", "excluded_costs": ["intercity_transport"],
    "preferences": ["历史街区", "当地美食"], "pace": "normal", "notes": "",
}


def dangling_count(dsn: str, revision_id: str) -> tuple[int, int]:
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("select id::text from evidence where revision_id = %s", (revision_id,))
        known = {row[0] for row in cur.fetchall()}
        cur.execute("select evidence_ids from activities where revision_id = %s", (revision_id,))
        total = 0
        dangling = 0
        for (ids,) in cur.fetchall():
            for evidence_id in ids or []:
                total += 1
                if evidence_id not in known:
                    dangling += 1
    return total, dangling


def main() -> int:
    dsn = dotenv_values(ROOT / ".env")["DATABASE_URL"]
    username = f"evref_{uuid.uuid4().hex[:8]}"
    client = TestClient(app, headers={"Origin": "http://testserver"})
    if register_and_login(client, json={"username": username, "password": "demo-password-1"}).status_code != 201:
        print("注册失败")
        return 1
    token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]

    created = client.post("/api/v1/itineraries/generate", json={"request": REQUEST},
                          headers={"X-CSRF-Token": token, "Idempotency-Key": f"evref-{uuid.uuid4().hex[:8]}"})
    if created.status_code != 202:
        print("提交失败", created.status_code, created.text[:200])
        auth_store.delete_user(username)
        return 1
    job_id = created.json()["data"]["job_id"]
    asyncio.run(Worker(poll_seconds=0).run_once())
    job = client.get(f"/api/v1/jobs/{job_id}").json()["data"]
    print("任务:", job["status"], job["stage"])
    if job["status"] != "succeeded":
        print("失败:", job["error"])
        auth_store.delete_user(username)
        return 1

    revision_id = job["result"]["revision_id"]
    total, dangling = dangling_count(dsn, revision_id)
    print(f"新版本证据引用 {total} 条，悬空 {dangling} 条")
    auth_store.delete_user(username)
    print(f"已清理测试账号 {username}")
    return 0 if dangling == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
