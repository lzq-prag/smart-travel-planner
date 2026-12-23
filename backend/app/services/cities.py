"""Resolve destinations against the live Amap administrative directory."""
import asyncio
import re

import httpx
import psycopg

from app.adapters.amap import AmapAdapter
from app.config import load_settings
from app.db import database_url
from app.errors import ServiceError
from time import monotonic

_cache: dict[str, tuple[float, list[dict]]] = {}

ALIASES = {"香江": "香港特别行政区", "港岛": "香港特别行政区", "香港": "香港特别行政区", "澳门": "澳门特别行政区",
           "濠江": "澳门特别行政区", "京城": "北京市", "魔都": "上海市", "羊城": "广州市",
           "鹏城": "深圳市", "榕城": "福州市", "鹭岛": "厦门市", "臺北": "台北市",
           "臺中": "台中市", "臺南": "台南市", "臺灣": "台湾"}


def normalize(name: str) -> str:
    name = name.strip().replace("臺", "台")
    return ALIASES.get(name, name)


def short(name: str) -> str:
    return re.sub(r"(?:特别行政区|自治县|自治州|市|县|区)$", "", name)


def register(code: str, name: str, center: tuple[float,float] | None = None) -> dict:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        lng, lat = center or (None, None)
        cur.execute("""insert into cities(code,name,provider_city_code,enabled,center_lng,center_lat)
                       values(%s,%s,%s,true,%s,%s) on conflict(code) do update set
                       center_lng=coalesce(excluded.center_lng,cities.center_lng),
                       center_lat=coalesce(excluded.center_lat,cities.center_lat)""", (code,name,code,lng,lat))
        cur.execute("""select name,enabled,exists(select 1 from documents where city_code=%s and status='active'),center_lng,center_lat
                       from cities where code=%s""", (code,code))
        stored, enabled, guides, lng, lat = cur.fetchone()
    result = {"code":code,"name":stored,"enabled":enabled,"has_local_guides":guides}
    if lng is not None and lat is not None:
        result["center"] = [float(lng),float(lat)]
    return result


async def resolve_city(name: str) -> list[dict]:
    name = normalize(name)
    if not name or len(name) > 40:
        return []
    cached = _cache.get(name)
    if cached and cached[0] > monotonic():
        return cached[1]
    settings = load_settings()
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = AmapAdapter(settings,client)
        try:
            data = await asyncio.wait_for(adapter._get("/config/district", {
                "key":settings.amap_api_key.get_secret_value(), "keywords":name,
                "subdistrict":0,"extensions":"base"}), 8)
        except TimeoutError:
            raise ServiceError("DEPENDENCY_UNAVAILABLE", "City lookup timed out") from None
    matches = {}
    for item in data.get("districts", []):
        code, label = str(item.get("adcode", "")), str(item.get("name", ""))
        if not re.fullmatch(r"[1-8][0-9]{5}", code) or not label:
            continue
        if item.get("level") not in ("city", "district") and code not in (
            "110000","120000","310000","500000","810000","820000"):
            continue
        if short(label) == short(name) or label == name:
            center = None
            try:
                lng, lat = map(float, str(item.get("center", "")).split(","))
                if -180 <= lng <= 180 and -90 <= lat <= 90:
                    center = (lng, lat)
            except ValueError:
                pass
            matches[code] = (label, center)
    resolved = [await asyncio.to_thread(register, code, label, center) for code,(label,center) in matches.items()]
    if len(resolved) > 1:
        # 同名区县只在真实存在多个候选时补查上级，便于用户确认。
        async with httpx.AsyncClient(trust_env=False) as client:
            adapter = AmapAdapter(settings, client)
            for city in resolved:
                code = city["code"]
                if code.endswith("00"):
                    continue
                parent = code[:2] + "0000" if code[:2] in ("11","12","31","50","81","82") else code[:4] + "00"
                try:
                    data = await asyncio.wait_for(adapter._get("/config/district", {
                        "key":settings.amap_api_key.get_secret_value(),"keywords":parent,"subdistrict":0}), 4)
                    parent_name = next((item.get("name") for item in data.get("districts", []) if item.get("adcode") == parent), None)
                    if parent_name:
                        city["name"] = f"{parent_name} · {city['name']}"
                except (ServiceError, TimeoutError):
                    pass
    if resolved:
        if len(_cache) >= 128:
            _cache.pop(next(iter(_cache)))
        _cache[name] = (monotonic()+3600,resolved)
    return resolved
