"""F12 地点图片：为行程实际引用的 POI 补齐高德图片。

图片只是展示增强，任何失败都不能影响生成/修改主流程；
同一 POI 的高德详情有 10 分钟进程内缓存，避免重复取图消耗配额。
"""
import asyncio

import httpx

from app.adapters.amap import AmapAdapter
from app.config import Settings
from app.errors import ServiceError
from app.observability import log_event
from app.poi_store import provider_ids_for, save_photos

MAX_PHOTOS = 5
CONCURRENCY = 4


async def enrich_photos(poi_ids: list[str | None], settings: Settings) -> None:
    ids = sorted({poi_id for poi_id in poi_ids if poi_id})
    if not ids:
        return
    try:
        async with asyncio.timeout(3):
            await _fetch_and_save(ids, settings)
    except Exception as exc:
        log_event("place_photos_unavailable", error_type=type(exc).__name__)


async def _fetch_and_save(ids: list[str], settings: Settings) -> None:
    mapping = await asyncio.to_thread(provider_ids_for, ids)
    if not mapping:
        return

    semaphore = asyncio.Semaphore(CONCURRENCY)
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = AmapAdapter(settings, client)

        async def fetch(poi_uuid: str, provider_id: str) -> tuple[str, list[dict]]:
            async with semaphore:
                try:
                    return poi_uuid, await adapter.photos(provider_id, limit=MAX_PHOTOS)
                except ServiceError:
                    return poi_uuid, []

        results = await asyncio.gather(*(fetch(poi, provider) for poi, provider in mapping.items()))

    await asyncio.to_thread(save_photos, {poi: photos for poi, photos in results if photos})
