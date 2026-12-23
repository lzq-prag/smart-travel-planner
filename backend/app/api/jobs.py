"""任务查询与取消接口。

契约见 openapi.yaml 的 JobView：job_id / type / status / stage / progress_hint / result / error。
非本人任务与不存在统一 404。
"""
import asyncio

from fastapi import APIRouter, Depends, Request, Response

from app import job_store
from app.api.auth import current_user, require_csrf
from app.errors import ServiceError
from app.main_helpers import envelope, uuid_or_404

router = APIRouter(prefix="/api/v1", tags=["jobs"])


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request, user: dict = Depends(current_user)):
    data = await asyncio.to_thread(job_store.get_for_owner, user["user_id"], uuid_or_404(job_id))
    if data is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    response = envelope(data, request)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/jobs/{job_id}/cancel", status_code=204)
async def cancel_job(
    job_id: str,
    user: dict = Depends(current_user),
    _: None = Depends(require_csrf),
):
    status = await asyncio.to_thread(job_store.cancel, user["user_id"], uuid_or_404(job_id))
    if status is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
