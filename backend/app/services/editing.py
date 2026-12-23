"""F06 局部修改：只生成候选版本，不覆盖当前确认版本。

流程与生成一致，差别在于：以 base 版本为底稿，只让模型改目标日，
结果写成新的 candidate 版本，前端对比差异后再决定是否 confirm。
"""
import asyncio

import httpx

from app import revision_store
from app.config import load_settings
from app.adapters.dashscope import DashScopeAdapter
from app.services.ai import TravelAIService
from app.services.candidates import build_candidates
from app.services import hong_kong_places
from app.poi_store import official_hk_ids
from app.services.place_photos import enrich_photos
from app.services.retrieval import retrieve
from app.services.generation import _has_guides
from app.errors import ServiceError

EVIDENCE_SNIPPET_CHARS = 240


def _load_base(itinerary_id: str, base_revision_id: str):
    import psycopg

    from app.db import database_url

    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            "select 1 from revisions where id = %s and itinerary_id = %s",
            (base_revision_id, itinerary_id),
        )
        if not cur.fetchone():
            raise ValueError("base revision not found")
        request = revision_store.load_request(cur, base_revision_id)
        plan = revision_store.load_plan(cur, base_revision_id)
    return request, plan


async def run_edit(payload: dict, on_stage, owner_user_id: str, *, job_id: str, attempt: int = 1) -> dict:
    itinerary_id = payload["itinerary_id"]
    base_revision_id = payload["base_revision_id"]
    instruction = payload["instruction"]
    locked_keys = payload.get("locked_activity_keys") or []
    day_index = int(payload["day_index"])
    await asyncio.to_thread(revision_store.check_edit_scope, owner_user_id, itinerary_id,
                            base_revision_id, day_index)

    request, base_plan = await asyncio.to_thread(_load_base, itinerary_id, base_revision_id)

    on_stage("retrieve_or_candidates")
    candidates = await build_candidates(request.city_code)
    base_places = await asyncio.to_thread(revision_store.places_of_revision, base_revision_id)
    places = list({place.poi_id: place for place in [*candidates, *base_places]}.values())

    evidence = await asyncio.to_thread(revision_store.evidence_of_revision, base_revision_id)
    official = await asyncio.to_thread(official_hk_ids, [p.poi_id for p in places]) if request.city_code == "810000" else set()
    for place in places:
        evidence.setdefault(place.poi_id, {"source_type": "map", "title": place.name,
            "snippet": f"{hong_kong_places.SOURCE_NAME}：{place.address}" if place.poi_id in official else place.address,
            "source_url": hong_kong_places.SOURCE_URL if place.poi_id in official else None})
    chunks = None
    if await asyncio.to_thread(_has_guides, request.city_code):
        try:
            chunks = await retrieve(request.city_code, instruction, limit=4)
        except ServiceError:
            pass
    for chunk in chunks.chunks if chunks else ():
        evidence.setdefault(chunk.chunk_id, {
            "source_type": "guide",
            "title": chunk.document_title,
            "snippet": chunk.content[:EVIDENCE_SNIPPET_CHARS],
            "source_url": None,
        })

    on_stage("generate")
    settings = load_settings()
    async with httpx.AsyncClient(trust_env=False) as client:
        service = TravelAIService(DashScopeAdapter(settings, client))
        candidate = await service.edit(request, base_plan, day_index, instruction, places, evidence,
                                       locked_activity_keys=locked_keys)

    on_stage("validate")
    await enrich_photos([activity.poi_id for activity in candidate.value.plan.activities], settings)
    on_stage("persist")
    revision_id = await asyncio.to_thread(
        revision_store.create_candidate,
        itinerary_id,
        base_revision_id,
        request,
        candidate.value.plan,
        evidence,
        candidate.value.summary,
        owner_user_id=owner_user_id,
        day_index=day_index,
        job_id=job_id, attempt=attempt,
    )
    return {"itinerary_id": itinerary_id, "revision_id": revision_id}
