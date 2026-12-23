"""F12 路线：计算某个版本相邻活动之间的距离与耗时。

只做驾车与步行（高德 transit 需要更高权限，实测返回 10012）。
失败的单段不计入结果，只累加 unresolved_legs，避免一个点异常导致整份行程不可用。
"""
import asyncio

import httpx

from app import itinerary_store
from app.adapters.amap import AmapAdapter
from app.config import load_settings
from app.errors import ServiceError

SUPPORTED_MODES = ("driving", "walking")
MAX_LEGS = 40


def _coord(place: dict) -> str:
    return f"{place['lng']:.6f},{place['lat']:.6f}"


async def build_routes(owner_user_id: str, itinerary_id: str, revision_id: str, mode: str) -> dict:
    if mode not in SUPPORTED_MODES:
        raise ServiceError("VALIDATION_ERROR", "mode must be driving or walking")

    revision = await asyncio.to_thread(
        itinerary_store.get_revision, owner_user_id, itinerary_id, revision_id
    )
    if revision is None:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")

    settings = load_settings()
    days = []
    unresolved = 0
    used = 0

    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = AmapAdapter(settings, client)
        for day in revision["days"]:
            located = [activity for activity in day["activities"] if activity.get("place")]
            legs = []
            for previous, current in zip(located, located[1:]):
                if used >= MAX_LEGS:
                    break
                used += 1
                try:
                    leg = await adapter.direction(
                        mode, _coord(previous["place"]), _coord(current["place"])
                    )
                except ServiceError:
                    unresolved += 1
                    continue
                legs.append(
                    {
                        "from_activity_id": previous["id"],
                        "to_activity_id": current["id"],
                        "from_title": previous["title"],
                        "to_title": current["title"],
                        "distance_m": leg["distance_m"],
                        "duration_s": leg["duration_s"],
                    }
                )
            days.append({"day_index": day["day_index"], "legs": legs})

    return {
        "revision_id": revision["id"],
        "mode": mode,
        "days": days,
        "unresolved_legs": unresolved,
    }
