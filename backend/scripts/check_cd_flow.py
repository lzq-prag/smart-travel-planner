"""C/D 档真实链路自检：确认 → 导出（Worker 渲染）→ 下载 → 编辑候选 → 放弃 → 删除行程。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_cd_flow
导出走 Worker 一次（不调用模型）；编辑只验证 202 入队与范围校验，不触发模型。
"""
import asyncio
import json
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
from app.worker import Worker  # noqa: E402

REQUEST = TripRequest(city_code="350200", days=2, people=2, budget_fen=300000,
                      preferences=["历史街区"], notes="")


def insert_itinerary(dsn: str, owner_id: str) -> tuple[str, str]:
    itinerary_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("select id, name from pois where city_code = %s order by name, id limit 1",
                    (REQUEST.city_code,))
        place = cur.fetchone()
        if not place:
            raise RuntimeError("联调需要一个已核验的厦门地点")
        poi_id, place_name = place
        cur.execute(
            """insert into itineraries (id, owner_user_id, title, city_code, status)
               values (%s, %s, '厦门两日', '350200', 'draft')""",
            (itinerary_id, owner_id),
        )
        cur.execute(
            """insert into revisions (id, itinerary_id, revision_no, status, request_snapshot,
                                      summary, total_fen, warnings)
               values (%s, %s, 1, 'candidate', %s, '', 40000, '[]'::jsonb)""",
            (revision_id, itinerary_id, Json(REQUEST.model_dump(mode="json"))),
        )
        cur.execute(
            """insert into activities (id, revision_id, activity_key, day_index, order_index, kind,
                                       title, poi_id, start_time, end_time, duration_min, evidence_ids)
               values (%s, %s, 'a1', 1, 1, 'attraction', %s, %s, %s, %s, 120, '[]'::jsonb)""",
            (uuid.uuid4(), revision_id, place_name, poi_id, time(9, 0), time(11, 0)),
        )
        cur.execute(
            """insert into budget_items (id, revision_id, day_index, category, amount_fen, basis)
               values (%s, %s, 1, 'ticket', 40000, '门票 2 人')""",
            (uuid.uuid4(), revision_id),
        )
    return str(itinerary_id), str(revision_id)


def csrf(client) -> dict:
    token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token}


def main() -> int:
    dsn = dotenv_values(ROOT / ".env")["DATABASE_URL"]
    username = f"cd_{uuid.uuid4().hex[:8]}"
    client = TestClient(app, headers={"Origin": "http://testserver"})

    registered = register_and_login(client, json={"username": username, "password": "demo-password-1"})
    if registered.status_code != 201:
        print("注册失败", registered.text[:200])
        return 1
    owner_id = registered.json()["data"]["user_id"]

    itinerary_id, revision_id = insert_itinerary(dsn, owner_id)
    headers = csrf(client)

    # 1. 确认候选版本（首次 expected 为 null）
    confirmed = client.post(
        f"/api/v1/itineraries/{itinerary_id}/revisions/{revision_id}/confirm",
        json={"expected_current_revision_id": None}, headers=headers,
    )
    print("确认 →", confirmed.status_code, confirmed.json()["data"])
    assert confirmed.status_code == 200

    # 2. 列表应能看到已确认行程
    listed = client.get("/api/v1/itineraries").json()["data"]["items"]
    print(f"列表 → {len(listed)} 条")
    assert len(listed) == 1

    # 3. 导出（Markdown）→ 202 → Worker 渲染 → 列表 ready
    export_key = f"export-{uuid.uuid4().hex[:8]}"
    created = client.post(
        f"/api/v1/itineraries/{itinerary_id}/exports",
        json={"revision_id": revision_id, "format": "markdown"},
        headers={**headers, "Idempotency-Key": export_key},
    )
    print("创建导出 →", created.status_code)
    assert created.status_code == 202
    job_id = created.json()["data"]["job_id"]

    # 幂等：同键重试必须复用同一任务，且不新增导出记录
    retried = client.post(
        f"/api/v1/itineraries/{itinerary_id}/exports",
        json={"revision_id": revision_id, "format": "markdown"},
        headers={**headers, "Idempotency-Key": export_key},
    )
    same_job = retried.status_code == 202 and retried.json()["data"]["job_id"] == job_id
    print(f"同键重试 → {retried.status_code}，复用同一任务: {same_job}")
    assert same_job
    assert len(client.get(f"/api/v1/itineraries/{itinerary_id}/exports").json()["data"]) == 1

    processed = asyncio.run(Worker(poll_seconds=0).run_once())
    job = client.get(f"/api/v1/jobs/{job_id}").json()["data"]
    print(f"Worker 处理={processed} 任务状态={job['status']} stage={job['stage']} result={job['result']}")
    assert job["status"] == "succeeded"

    exports = client.get(f"/api/v1/itineraries/{itinerary_id}/exports").json()["data"]
    print("导出记录 →", [(item["format"], item["status"]) for item in exports])
    assert exports[0]["status"] == "ready" and exports[0]["download_url"]

    # 4. 下载
    download = client.get(exports[0]["download_url"])
    print("下载 →", download.status_code, download.headers.get("content-type"),
          f"{len(download.text)} 字符")
    assert download.status_code == 200 and "# 厦门两日" in download.text

    # 5. PDF 导出：受理 → Worker 渲染 → 下载
    pdf = client.post(
        f"/api/v1/itineraries/{itinerary_id}/exports",
        json={"revision_id": revision_id, "format": "pdf"},
        headers={**headers, "Idempotency-Key": f"pdf-{uuid.uuid4().hex[:8]}"},
    )
    print("PDF 导出 →", pdf.status_code)
    assert pdf.status_code == 202
    pdf_job_id = pdf.json()["data"]["job_id"]
    assert asyncio.run(Worker(poll_seconds=0).run_once())
    pdf_job = client.get(f"/api/v1/jobs/{pdf_job_id}").json()["data"]
    assert pdf_job["status"] == "succeeded"
    pdf_exports = [item for item in client.get(
        f"/api/v1/itineraries/{itinerary_id}/exports").json()["data"] if item["format"] == "pdf"]
    assert pdf_exports and pdf_exports[0]["status"] == "ready"
    pdf_download = client.get(pdf_exports[0]["download_url"])
    print("PDF 下载 →", pdf_download.status_code, pdf_download.headers.get("content-type"),
          f"{len(pdf_download.content)} 字节")
    assert pdf_download.status_code == 200
    assert "application/pdf" in pdf_download.headers["content-type"]
    assert pdf_download.content.startswith(b"%PDF")

    # 6. 编辑：范围校验 + 入队 + 取消（不触发生成模型）
    bad_edit = client.post(
        f"/api/v1/itineraries/{itinerary_id}/edits",
        json={"base_revision_id": revision_id, "instruction": "改第五天", "scope": {"day_index": 5}},
        headers={**headers, "Idempotency-Key": f"edit-bad-{uuid.uuid4().hex[:8]}"},
    )
    print("越界编辑 →", bad_edit.status_code, bad_edit.json()["error"]["code"])
    assert bad_edit.status_code == 422

    good_edit = client.post(
        f"/api/v1/itineraries/{itinerary_id}/edits",
        json={"base_revision_id": revision_id, "instruction": "第二天改成室内活动", "scope": {"day_index": 2}},
        headers={**headers, "Idempotency-Key": f"edit-{uuid.uuid4().hex[:8]}"},
    )
    print("编辑入队 →", good_edit.status_code)
    assert good_edit.status_code == 202
    edit_job = good_edit.json()["data"]["job_id"]
    cancelled = client.post(f"/api/v1/jobs/{edit_job}/cancel", headers=headers)
    print("取消编辑任务 →", cancelled.status_code)
    assert cancelled.status_code == 204

    # 取消导出任务后，导出记录不能继续显示排队
    pending = client.post(
        f"/api/v1/itineraries/{itinerary_id}/exports",
        json={"revision_id": revision_id, "format": "markdown"},
        headers={**headers, "Idempotency-Key": f"cancel-{uuid.uuid4().hex[:8]}"},
    )
    pending_job = pending.json()["data"]["job_id"]
    cancelled = client.post(f"/api/v1/jobs/{pending_job}/cancel", headers=headers)
    statuses = [item["status"] for item in
                client.get(f"/api/v1/itineraries/{itinerary_id}/exports").json()["data"]]
    print("取消导出任务 →", cancelled.status_code, "| 导出记录状态:", statuses)
    assert cancelled.status_code == 204
    assert "queued" not in statuses, "取消后不应再显示排队"

    # 7. 已确认版本不能放弃；行程删除后全部 404
    discard = client.delete(f"/api/v1/itineraries/{itinerary_id}/revisions/{revision_id}", headers=headers)
    print("放弃已确认版本 →", discard.status_code, discard.json()["error"]["code"])
    assert discard.status_code == 409

    deleted = client.delete(f"/api/v1/itineraries/{itinerary_id}", headers=headers)
    print("删除行程 →", deleted.status_code)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/itineraries/{itinerary_id}").status_code == 404
    assert client.get(f"/api/v1/itineraries/{itinerary_id}/exports").status_code == 404

    auth_store.delete_user(username)
    print(f"已清理测试账号 {username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
