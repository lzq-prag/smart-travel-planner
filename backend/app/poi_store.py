"""地点入库：把高德候选写入 pois，并返回「高德 POI ID → pois.id」映射。

下游（生成编排）用 pois.id 作为 poi_id 与证据 ID，因为 activities.poi_id / evidence.poi_id
都是引用 pois 的 uuid；高德原始 ID 只作为 provider_poi_id 保留。
"""
from uuid import uuid4

import psycopg
from psycopg.types.json import Json

from app.adapters.maps import Place
from app.db import database_url

PROVIDER = "amap"


def upsert_places(places: list[Place], *, provider: str = PROVIDER) -> dict[str, str]:
    if not places:
        return {}
    rows = [(uuid4(), provider, p.poi_id, p.city_code, p.name, p.address, p.lng, p.lat) for p in places]
    provider_ids = [p.poi_id for p in places]
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.executemany(
            """insert into pois (id, provider, provider_poi_id, city_code, name, address, lng, lat,
                                 coord_system, fetched_at)
               values (%s, %s, %s, %s, %s, %s, %s, %s, 'GCJ02', now())
               on conflict (provider, provider_poi_id, city_code) do update
                  set name = excluded.name,
                      address = excluded.address,
                      lng = excluded.lng,
                      lat = excluded.lat,
                      fetched_at = now()
                  where pois.city_code = excluded.city_code""",
            rows,
        )
        cur.execute(
            "select provider_poi_id, id from pois where provider = %s and provider_poi_id = any(%s) and city_code = %s",
            (provider, provider_ids, places[0].city_code),
        )
        return {provider_id: str(poi_uuid) for provider_id, poi_uuid in cur.fetchall()}


def official_hk_ids(poi_ids: list[str]) -> set[str]:
    if not poi_ids:
        return set()
    from app.services.hong_kong_places import PROVIDER as HK_PROVIDER
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select id from pois where provider=%s and id=any(%s::uuid[])", (HK_PROVIDER,poi_ids))
        return {str(row[0]) for row in cur.fetchall()}


def provider_ids_for(poi_ids: list[str]) -> dict[str, str]:
    """pois.id → 高德 provider_poi_id；只处理高德来源的地点。"""
    if not poi_ids:
        return {}
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            "select id, provider_poi_id from pois where provider = %s and id = any(%s)",
            (PROVIDER, poi_ids),
        )
        return {str(poi_uuid): provider_id for poi_uuid, provider_id in cur.fetchall()}


def save_photos(photos_by_poi: dict[str, list[dict]]) -> None:
    """写入地点图片；取图失败的地点保持原值，不覆盖已有图片。"""
    if not photos_by_poi:
        return
    rows = [(Json(photos), poi_id) for poi_id, photos in photos_by_poi.items() if photos]
    if not rows:
        return
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.executemany("update pois set photos = %s where id = %s", rows)
