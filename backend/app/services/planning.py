"""F01 解析接口的服务封装：把 TravelAIService 接到真实百炼适配器。

独立成函数是为了路由保持薄、测试能打桩。模型调用失败时异常直接向上抛，
由 main.py 的统一异常处理器按附录 A 映射为 HTTP 响应。
"""
import asyncio

import httpx

from app.adapters.dashscope import DashScopeAdapter, StructuredResult
from app.config import load_settings
from app.schemas import ParsedRequirements
from app.services.ai import TravelAIService


def _city_catalog() -> list[tuple[str, str]]:
    """解析需要城市码表：模型不能凭空产生 6 位 adcode。"""
    import psycopg

    from app.db import database_url

    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select code, name from cities where enabled order by code")
        return [(row[0], row[1]) for row in cur.fetchall()]


async def parse_requirements(text: str) -> StructuredResult[ParsedRequirements]:
    settings = load_settings()
    cities = await asyncio.to_thread(_city_catalog)
    async with httpx.AsyncClient(trust_env=False) as client:
        service = TravelAIService(DashScopeAdapter(settings, client))
        return await service.parse(text, cities)
