"""F03 候选地点：无本地攻略时，从地图服务取候选并校验同城。

一次生成会用若干个关键词检索（景点/博物馆/公园），合并去重后入库 pois，
返回的 Place.poi_id 已替换为 pois.id（uuid），供生成时的 poi_id 与证据 ID 引用。
"""
import asyncio
from itertools import zip_longest
from time import perf_counter

from app.errors import ServiceError

import httpx
import psycopg

from app.adapters.amap import AmapAdapter
from app.adapters.maps import Place
from app.config import load_settings
from app.db import database_url
from app.poi_store import upsert_places
from app.services import hong_kong_places
from app.observability import log_event

DEFAULT_QUERIES = ("景点", "博物馆", "公园")
PER_QUERY_LIMIT = 10
TOTAL_LIMIT = 20


def _city_name(city_code: str) -> str:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select name from cities where code = %s", (city_code,))
        row = cur.fetchone()
    return row[0] if row else ""


async def build_candidates(
    city_code: str,
    keywords: tuple[str, ...] = DEFAULT_QUERIES,
    per_query: int = PER_QUERY_LIMIT,
    limit: int = TOTAL_LIMIT,
) -> list[Place]:
    started = perf_counter()
    settings = load_settings()
    city_name = await asyncio.to_thread(_city_name, city_code)
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = AmapAdapter(settings, client)
        semaphore = asyncio.Semaphore(2)
        daily_limit = asyncio.Event()

        async def search(keyword):
            async with semaphore:
                if daily_limit.is_set():
                    return []
                for attempt in range(2):
                    try:
                        return await asyncio.wait_for(adapter.search_places(
                            city_code, keyword, offset=per_query, city_name=city_name), 6)
                    except ServiceError as exc:
                        if exc.details.get("daily_limit"):
                            daily_limit.set()
                            return []
                        if attempt == 0:
                            await asyncio.sleep(0.8)
                    except TimeoutError:
                        pass
                return []

        groups = await asyncio.gather(*(search(keyword) for keyword in keywords))

    merged: dict[str, Place] = {}
    for row in zip_longest(*groups):
        for place in row:
            if place and place.city_code == city_code:
                merged.setdefault(place.poi_id, place)
    selected = list(merged.values())[:limit]
    if not selected:
        cached = await asyncio.to_thread(_cached_places, city_code, limit)
        if city_code == "810000" and len(cached) < 4:
            official = await hong_kong_places.fetch_places(settings, limit)
            if official:
                mapping = await asyncio.to_thread(upsert_places, official, provider=hong_kong_places.PROVIDER)
                cached.extend(p.model_copy(update={"poi_id": mapping[p.poi_id]}) for p in official if p.poi_id in mapping)
        log_event("map_candidates", elapsed_ms=round((perf_counter()-started)*1000), candidates=len(cached), cache_fallback=True, daily_limit=daily_limit.is_set())
        return list({p.poi_id:p for p in cached}.values())[:limit]
    log_event("map_candidates", elapsed_ms=round((perf_counter()-started)*1000), candidates=len(selected), cache_fallback=False)
    mapping = await asyncio.to_thread(upsert_places, selected)
    return [
        Place(
            poi_id=mapping[place.poi_id],
            city_code=place.city_code,
            name=place.name,
            address=place.address,
            lng=place.lng,
            lat=place.lat,
        )
        for place in selected
        if place.poi_id in mapping
    ]



def _cached_places(city_code: str, limit: int) -> list[Place]:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("""select id,name,address,lng,lat from pois where city_code=%s
                       and fetched_at > now() - interval '1 day' order by fetched_at desc limit %s""",
                    (city_code,limit))
        return [Place(poi_id=str(row[0]),city_code=city_code,name=row[1],address=row[2],lng=row[3],lat=row[4])
                for row in cur.fetchall()]
