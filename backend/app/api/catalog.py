"""城市目录接口：返回可规划城市及其是否有本地攻略。

`has_local_guides` 不落列，由 documents 是否存在 active 记录派生（设计文档 7.4），
这样语料更新后无需同步维护状态字段。
"""
import asyncio

import psycopg
from fastapi import APIRouter, Depends, Query, Request

from app.api.auth import current_user
from app.db import database_url
from app.main_helpers import envelope
from app.services.weather import fetch_forecast
from app.services.cities import resolve_city

router = APIRouter(prefix="/api/v1", tags=["catalog"])


def fetch_cities() -> list[tuple]:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            """select c.code, c.name, c.enabled,
                      exists(select 1 from documents d
                             where d.city_code = c.code and d.status = 'active') as has_guides, c.center_lng, c.center_lat
               from cities c
               where c.enabled
               order by c.code"""
        )
        return cur.fetchall()


@router.get("/cities")
async def list_cities(request: Request, user: dict = Depends(current_user)):
    rows = await asyncio.to_thread(fetch_cities)
    data = []
    for code, name, enabled, has_guides, *center in rows:
        item = {"code": code, "name": name, "has_local_guides": bool(has_guides), "enabled": bool(enabled)}
        if center and all(value is not None for value in center):
            item["center"] = [float(value) for value in center]
        data.append(item)
    return envelope(data, request)


@router.get("/cities/search")
async def search_cities(request: Request, name: str = Query(min_length=1, max_length=40), user: dict = Depends(current_user)):
    return envelope(await resolve_city(name), request)


@router.get("/cities/{code}/weather")
async def city_weather(code: str, request: Request, user: dict = Depends(current_user)):
    data = await fetch_forecast(code)
    return envelope(data, request)
