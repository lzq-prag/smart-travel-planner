"""行程写操作接口（C/D 档）：局部修改、确认版本、放弃候选、删除行程、导出。

共同规则：需要会话；写操作需要 CSRF；非本人与不存在统一 404。
"""
import asyncio

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app import itinerary_store, job_store, revision_store
from app.api.auth import current_user, require_csrf
from app.api.catalog import fetch_cities
from app.errors import ServiceError
from app.main_helpers import envelope, uuid_or_404
from app.schemas import TripRequest
from app.services.ai import require_local_edit

router = APIRouter(prefix="/api/v1", tags=["itineraries"])


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: TripRequest
    alternatives: int | None = Field(default=None, strict=True, ge=2, le=3)


class EditScope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day_index: int = Field(ge=1, le=5)


class EditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_revision_id: str
    instruction: str = Field(min_length=1, max_length=2000)
    scope: EditScope
    locked_activity_keys: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("locked_activity_keys")
    @classmethod
    def normalize_keys(cls, keys: list[str]) -> list[str]:
        if any(not key.strip() or len(key) > 64 for key in keys):
            raise ValueError("Invalid activity key")
        return [key.strip() for key in keys]


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_current_revision_id: str | None = None


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision_id: str
    format: str


def _idempotency_key(value: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=128)) -> str:
    return value


@router.post("/itineraries/generate", status_code=202)
async def generate(
    body: GenerateRequest,
    request: Request,
    user: dict = Depends(current_user),
    _: None = Depends(require_csrf),
    idempotency_key: str = Depends(_idempotency_key),
):
    payload = {"request": body.request.model_dump(mode="json")}
    if body.alternatives is not None:
        payload["alternatives"] = body.alternatives
    result = await asyncio.to_thread(
        job_store.enqueue, user["user_id"], "generate", payload, idempotency_key
    )
    return envelope({"job_id": result["job_id"]}, request, status=202)


@router.post("/itineraries/{id}/edits", status_code=202)
async def create_edit(
    id: str,
    body: EditRequest,
    request: Request,
    user: dict = Depends(current_user),
    _: None = Depends(require_csrf),
    idempotency_key: str = Depends(_idempotency_key),
):
    itinerary_id = uuid_or_404(id)
    base_revision_id = uuid_or_404(body.base_revision_id)
    base = await asyncio.to_thread(
        revision_store.check_edit_scope,
        user["user_id"], itinerary_id, base_revision_id, body.scope.day_index, body.locked_activity_keys,
    )
    cities = await asyncio.to_thread(fetch_cities)
    require_local_edit(body.instruction, base, [(code, name) for code, name, *_ in cities])
    payload = {
        "itinerary_id": itinerary_id,
        "base_revision_id": base_revision_id,
        "instruction": body.instruction,
        "day_index": body.scope.day_index,
    }
    if body.locked_activity_keys:
        payload["locked_activity_keys"] = body.locked_activity_keys
    result = await asyncio.to_thread(
        job_store.enqueue, user["user_id"], "edit", payload, idempotency_key
    )
    return envelope({"job_id": result["job_id"]}, request, status=202)


@router.post("/itineraries/{id}/revisions/{rid}/confirm")
async def confirm_revision(
    id: str,
    rid: str,
    body: ConfirmRequest,
    request: Request,
    user: dict = Depends(current_user),
    _: None = Depends(require_csrf),
):
    itinerary_id = uuid_or_404(id)
    revision_id = uuid_or_404(rid)
    expected = uuid_or_404(body.expected_current_revision_id) if body.expected_current_revision_id else None
    current = await asyncio.to_thread(
        revision_store.confirm_revision, user["user_id"], itinerary_id, revision_id, expected
    )
    return envelope({"current_revision_id": current}, request)


@router.delete("/itineraries/{id}/revisions/{rid}", status_code=204)
async def discard_revision(
    id: str,
    rid: str,
    user: dict = Depends(current_user),
    _: None = Depends(require_csrf),
):
    itinerary_id = uuid_or_404(id)
    revision_id = uuid_or_404(rid)
    await asyncio.to_thread(
        revision_store.delete_revision_candidate, user["user_id"], itinerary_id, revision_id
    )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.delete("/itineraries/{id}", status_code=204)
async def delete_itinerary(
    id: str,
    draft_only: bool = False,
    user: dict = Depends(current_user),
    _: None = Depends(require_csrf),
):
    itinerary_id = uuid_or_404(id)
    deleted = await asyncio.to_thread(
        revision_store.soft_delete_itinerary, user["user_id"], itinerary_id, draft_only=draft_only
    )
    if not deleted:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/itineraries/{id}/exports", status_code=202)
async def create_export(
    id: str,
    body: ExportRequest,
    request: Request,
    user: dict = Depends(current_user),
    _: None = Depends(require_csrf),
    idempotency_key: str = Depends(_idempotency_key),
):
    itinerary_id = uuid_or_404(id)
    revision_id = uuid_or_404(body.revision_id)
    if body.format not in ("markdown", "pdf", "ics"):
        raise ServiceError("VALIDATION_ERROR", "Unsupported export format")

    job_id = await asyncio.to_thread(
        revision_store.enqueue_export,
        user["user_id"], itinerary_id, revision_id, body.format, idempotency_key,
    )
    return envelope({"job_id": job_id}, request, status=202)


@router.get("/itineraries/{id}/exports")
async def list_exports(id: str, request: Request, user: dict = Depends(current_user)):
    itinerary_id = uuid_or_404(id)
    items = await asyncio.to_thread(revision_store.list_exports, user["user_id"], itinerary_id)
    if items is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    return envelope(items, request)


@router.get("/itineraries")
async def list_itineraries(
    request: Request,
    user: dict = Depends(current_user),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    city_code: str | None = Query(None, pattern=r"^\d{6}$"),
    date_sort: str = Query("updated", pattern=r"^(updated|latest|earliest)$"),
):
    items, total = await asyncio.to_thread(
        itinerary_store.list_itineraries, user["user_id"], page, page_size, city_code, date_sort
    )
    return envelope({"items": items, "page": page, "page_size": page_size, "total": total}, request)


@router.get("/itineraries/{id}")
async def get_itinerary(id: str, request: Request, user: dict = Depends(current_user)):
    itinerary_id = uuid_or_404(id)
    data = await asyncio.to_thread(itinerary_store.get_itinerary, user["user_id"], itinerary_id)
    if data is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    return envelope(data, request)


@router.get("/itineraries/{id}/revisions")
async def list_revisions(
    id: str,
    request: Request,
    user: dict = Depends(current_user),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
):
    itinerary_id = uuid_or_404(id)
    result = await asyncio.to_thread(
        itinerary_store.list_revisions, user["user_id"], itinerary_id, page, page_size
    )
    if result is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    items, total = result
    return envelope({"items": items, "page": page, "page_size": page_size, "total": total}, request)


@router.get("/itineraries/{id}/revisions/{rid}")
async def get_revision(id: str, rid: str, request: Request, user: dict = Depends(current_user)):
    itinerary_id = uuid_or_404(id)
    revision_id = uuid_or_404(rid)
    data = await asyncio.to_thread(
        itinerary_store.get_revision, user["user_id"], itinerary_id, revision_id
    )
    if data is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    return envelope(data, request)
