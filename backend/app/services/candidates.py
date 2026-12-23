"""F03 候选地点：无本地攻略时，从地图服务取候选并校验同城。

一次生成会用若干个关键词检索（景点/博物馆/公园），合并去重后入库 pois，
返回的 Place.poi_id 已替换为 pois.id（uuid），供生成时的 poi_id 与证据 ID 引用。
"""
import asyncio
from itertools import zip_longest

from app.errors import ServiceError

import httpx
import psycopg

from app.adapters.amap import AmapAdapter
from app.adapters.maps import Place
from app.config import load_settings
from app.db import database_url
from app.poi_store import upsert_places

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
    settings = load_settings()
    city_name = await asyncio.to_thread(_city_name, city_code)
    groups = []
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = AmapAdapter(settings, client)
        for keyword in keywords:
            if keyword not in DEFAULT_QUERIES:
                await asyncio.sleep(0.25)
            try:
                places = await adapter.search_places(city_code, keyword, offset=per_query, city_name=city_name)
            except ServiceError as exc:
                if keyword in DEFAULT_QUERIES or exc.code not in ("RATE_LIMITED", "DEPENDENCY_UNAVAILABLE", "MAP_UNAVAILABLE"):
                    raise
                break
            groups.append(places)

    merged: dict[str, Place] = {}
    for row in zip_longest(*groups):
        for place in row:
            if place and place.city_code == city_code:
                merged.setdefault(place.poi_id, place)
    selected = list(merged.values())[:limit]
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
