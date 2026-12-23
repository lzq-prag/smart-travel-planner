"""分享管理需要会话，分享内容仅凭随机 token 只读访问。"""
import asyncio
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict

from app import share_store
from app.api.auth import current_user, require_csrf
from app.errors import ServiceError
from app.main_helpers import envelope, uuid_or_404
from app.observability import log_event


router = APIRouter(prefix="/api/v1", tags=["shares"])


class ShareCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision_id: str


@router.post("/itineraries/{id}/shares", status_code=201)
async def create_share(id: str, body: ShareCreateRequest, request: Request,
                       user: dict = Depends(current_user), _: None = Depends(require_csrf)):
    itinerary_id, revision_id = uuid_or_404(id), uuid_or_404(body.revision_id)
    data = await asyncio.to_thread(share_store.create_share, user["user_id"], itinerary_id, revision_id)
    log_event("share_created", itinerary_id=itinerary_id)
    response = envelope(data, request, status=201)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/itineraries/{id}/shares")
async def list_shares(id: str, request: Request, user: dict = Depends(current_user)):
    items = await asyncio.to_thread(share_store.list_shares, user["user_id"], uuid_or_404(id))
    if items is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    response = envelope(items, request)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.delete("/shares/{share_id}", status_code=204)
async def revoke_share(share_id: str, user: dict = Depends(current_user), _: None = Depends(require_csrf)):
    revoked = await asyncio.to_thread(share_store.revoke_share, user["user_id"], uuid_or_404(share_id))
    if not revoked:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/shared/{token}")
async def read_shared(token: str, request: Request):
    result = await asyncio.to_thread(share_store.get_shared_with_metadata, token)
    if result is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    view, expires_at, city_name = result
    response = envelope(view, request)
    response.headers["X-Share-Expires-At"] = expires_at
    response.headers["X-Share-City-Name"] = quote(city_name, safe="")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response
