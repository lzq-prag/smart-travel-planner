"""F12 路线接口：返回某版本按天的相邻活动距离与耗时。

契约新增（openapi.yaml）：GET /itineraries/{id}/revisions/{rid}/routes
"""
import asyncio

from fastapi import APIRouter, Depends, Query, Request

from app.api.auth import current_user
from app.main_helpers import envelope, uuid_or_404
from app.services.routes import build_routes

router = APIRouter(prefix="/api/v1", tags=["itineraries"])


@router.get("/itineraries/{id}/revisions/{rid}/routes")
async def get_routes(
    id: str,
    rid: str,
    request: Request,
    user: dict = Depends(current_user),
    mode: str = Query("driving", pattern="^(driving|walking)$"),
):
    itinerary_id = uuid_or_404(id)
    revision_id = uuid_or_404(rid)
    data = await build_routes(user["user_id"], itinerary_id, revision_id, mode)
    warnings = []
    if data["unresolved_legs"]:
        warnings.append(
            {"code": "ROUTE_PARTIAL", "message": f"{data['unresolved_legs']} 段路线未能计算"}
        )
    return envelope(data, request, warnings=warnings)
