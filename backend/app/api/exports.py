"""导出下载：按格式直接返回文件流，不包裹 JSON。"""
import asyncio

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from app import revision_store
from app.api.auth import current_user
from app.errors import ServiceError
from app.main_helpers import uuid_or_404
from app.services.exporting import resolve_path

router = APIRouter(prefix="/api/v1", tags=["exports"])
EXPORT_FILE_TYPES = {
    "markdown": ("text/markdown", "md"),
    "pdf": ("application/pdf", "pdf"),
    "ics": ("text/calendar; charset=utf-8", "ics"),
}


@router.get("/exports/{export_id}/download")
async def download_export(export_id: str, user: dict = Depends(current_user)):
    identifier = uuid_or_404(export_id)
    data = await asyncio.to_thread(revision_store.get_export_for_download, user["user_id"], identifier)
    if data is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    if data["status"] == "expired":
        raise ServiceError("EXPORT_EXPIRED", "Export file has expired")
    if data["status"] != "ready":
        raise ServiceError("EXPORT_NOT_READY", "Export file is not ready yet")

    path = resolve_path(data["storage_key"])
    if not path.exists():
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    media_type, suffix = EXPORT_FILE_TYPES[data["format"]]
    return FileResponse(
        path,
        media_type=media_type,
        filename=f"itinerary-{identifier}.{suffix}",
        headers={"Cache-Control": "private, no-store"},
    )
