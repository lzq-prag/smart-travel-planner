"""F01 解析接口的服务封装：把 TravelAIService 接到真实百炼适配器。

独立成函数是为了路由保持薄、测试能打桩。模型调用失败时异常直接向上抛，
由 main.py 的统一异常处理器按附录 A 映射为 HTTP 响应。
"""
import asyncio
import re

import httpx

from app.adapters.dashscope import DashScopeAdapter, StructuredResult
from app.config import load_settings
from app.schemas import Conflict, ParsedRequirements
from app.services.cities import ALIASES, normalize, resolve_city, short
from app.errors import ServiceError
from app.services.ai import TravelAIService


class DestinationParse(ParsedRequirements):
    destination: str | None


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
        result = await service.parse(text, cities, schema=DestinationParse)
    value = result.value
    code = value.fields.city_code
    if code not in dict(cities):
        code = None
    destination = value.destination
    if not destination and not code:
        alias = next((name for name in ALIASES if re.search(r"(?:去|到|前往|游览|目的地[是为]?)\s*" + re.escape(name), text)), None)
        if alias:
            destination = normalize(alias)
    if destination and not any(c.field == "city_code" for c in value.conflicts):
        if not code or short(normalize(destination)) != short(dict(cities)[code]):
            code = None
            try:
                matches = await resolve_city(destination)
            except ServiceError:
                matches = []
                value.conflicts.append(Conflict(field="city_code", message="城市查询暂不可用，请稍后重试或选择已登记城市。"))
            if len(matches) == 1 and matches[0]["enabled"]:
                code = matches[0]["code"]
            else:
                names = "、".join(f"{m['name']}（{m['code']}）" for m in matches)
                value.conflicts.append(Conflict(field="city_code", message=(
                    f"目的地存在歧义，请选择：{names}" if names else "请确认中国境内目的地的完整行政区名称。")))
    if any(c.field == "city_code" for c in value.conflicts):
        code = None
    value.fields.city_code = code
    value.missing_fields = [f for f in ("city_code", "days", "people", "budget_fen") if getattr(value.fields, f) is None]
    return StructuredResult(ParsedRequirements.model_validate(value.model_dump(exclude={"destination"})), result.calls)
