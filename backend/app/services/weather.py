"""高德天气：当日与未来 3 天预报（F11）。

只做预报，不猜历史；返回结构与 openapi 的 WeatherView 一致。
温度按整数摄氏度解析（高德返回字符串）。
行程生成仅参考与实际出行日期匹配的预报，服务不可用时静默降级。
"""
import asyncio
from datetime import date, timedelta

import httpx
import psycopg

from app.adapters.amap import AmapAdapter
from app.config import load_settings
from app.db import database_url
from app.errors import ServiceError
from app.observability import log_event
from app.schemas import TripRequest


BAD_WEATHER_KEYWORDS = ("雨", "雪", "雷", "冰雹", "沙尘", "浮尘", "扬沙")


def city_info(city_code: str) -> tuple[str, bool] | None:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select name, enabled from cities where code = %s", (city_code,))
        row = cur.fetchone()
    return (row[0], bool(row[1])) if row else None


async def fetch_forecast(city_code: str) -> dict:
    info = await asyncio.to_thread(city_info, city_code)
    if not info or not info[1]:
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found")
    city_name = info[0]

    settings = load_settings()
    async with httpx.AsyncClient(trust_env=False) as client:
        raw = await AmapAdapter(settings, client).forecast(city_code, city_name=city_name)
    return raw


def summarize_trip_weather(start_date: date | None, days: int, forecast: dict) -> tuple[list[str], list[str]]:
    if start_date is None or not forecast.get("days"):
        return [], []

    by_date = {item["date"]: item for item in forecast["days"]}
    notes, warnings = [], []
    for day_index in range(1, days + 1):
        target = (start_date + timedelta(days=day_index - 1)).isoformat()
        if target not in by_date:
            continue
        item = by_date[target]
        day_weather = item["day_weather"]
        night_weather = item["night_weather"]
        weather = day_weather or "白天天气未知"
        if night_weather and night_weather != day_weather:
            weather += f"，夜间{night_weather}"
        label = f"第{day_index}天（{target}）"
        notes.append(f"{label}：{weather}，{item['night_temp_c']}~{item['day_temp_c']}℃，"
                     f"{item['day_wind']}风 {item['day_power']} 级")
        if any(keyword in day_weather or keyword in night_weather for keyword in BAD_WEATHER_KEYWORDS):
            warnings.append(f"{label}预报{weather}，生成时已优先考虑室内安排，请携带雨具并准备室内备选。")
    return notes, warnings


async def load_weather_advice(request: TripRequest, *, job_id: str | None = None) -> tuple[list[str], list[str]]:
    if request.start_date is None:
        return [], []
    try:
        forecast = await fetch_forecast(request.city_code)
        return summarize_trip_weather(request.start_date, request.days, forecast)
    except ServiceError as exc:
        log_event("weather_skipped", job_id=job_id, code=exc.code)
        return [], []
