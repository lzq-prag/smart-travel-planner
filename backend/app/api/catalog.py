"""城市目录接口：返回可规划城市及其是否有本地攻略。

`has_local_guides` 不落列，由 documents 是否存在 active 记录派生（设计文档 7.4），
这样语料更新后无需同步维护状态字段。
"""
import asyncio

import psycopg
from fastapi import APIRouter, Depends, Request

from app.api.auth import current_user
from app.db import database_url
from app.main_helpers import envelope
from app.services.weather import fetch_forecast

router = APIRouter(prefix="/api/v1", tags=["catalog"])


def fetch_cities() -> list[tuple]:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            """select c.code, c.name, c.enabled,
                      exists(select 1 from documents d
                             where d.city_code = c.code and d.status = 'active') as has_guides
               from cities c
               where c.enabled
               order by c.code"""
        )
        return cur.fetchall()


@router.get("/cities")
async def list_cities(request: Request, user: dict = Depends(current_user)):
    rows = await asyncio.to_thread(fetch_cities)
    data = [
        {"code": code, "name": name, "has_local_guides": bool(has_guides), "enabled": bool(enabled)}
        for code, name, enabled, has_guides in rows
    ]
    return envelope(data, request)


@router.get("/cities/{code}/weather")
async def city_weather(code: str, request: Request, user: dict = Depends(current_user)):
    data = await fetch_forecast(code)
    return envelope(data, request)
