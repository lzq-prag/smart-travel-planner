"""高德地图 Web 服务适配器：地点检索与同城校验。

设计约束（设计文档 8.9、9.2）：
- 只由服务端调用，浏览器 Key 与 Web 服务 Key 分离；
- 请求带 citylimit=true，但仍逐条校验返回点的行政区是否属于目标城市；
- 不把供应商原始错误文本透给前端，统一映射为 MAP_UNAVAILABLE / DEPENDENCY_UNAVAILABLE；
- 同一城市同一关键词做短时缓存，避免调试与重试把配额刷光。
"""
import time
from dataclasses import dataclass

import httpx

from app.adapters.maps import Place
from app.config import Settings
from app.errors import ServiceError

CACHE_TTL_SECONDS = 600
# POI 的 adcode 是区县级；市级码去掉末尾 0 后作为前缀比较：
# 350500 → 3505（泉州各区县 3505xx）；110000 → 11（北京各区 1101xx）。
_PREFIX_LEN = 4


def city_prefix(city_code: str) -> str:
    if city_code.endswith("0000"):
        return city_code[:2]
    if city_code.endswith("00"):
        return city_code[:4]
    return city_code


@dataclass(frozen=True)
class _DirectionEntry:
    expires_at: float
    payload: dict


@dataclass(frozen=True)
class _WeatherEntry:
    expires_at: float
    payload: dict


@dataclass(frozen=True)
class _CacheEntry:
    expires_at: float
    places: tuple[Place, ...]


@dataclass(frozen=True)
class _PhotosEntry:
    expires_at: float
    photos: tuple[dict, ...]


class AmapAdapter:
    _cache: dict[tuple[str, str], _CacheEntry] = {}

    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings = settings
        self.client = client

    async def search_places(
        self, city_code: str, keywords: str, offset: int = 10, city_name: str | None = None
    ) -> list[Place]:
        cache_key = (city_code, f"{keywords}|{offset}")
        cached = self._cache.get(cache_key)
        if cached and cached.expires_at > time.monotonic():
            return list(cached.places)

        payload = await self._get(
            "/place/text",
            {
                "key": self.settings.amap_api_key.get_secret_value(),
                "keywords": keywords,
                "city": city_code,
                "citylimit": "true",
                "offset": offset,
                "page": 1,
                "extensions": "all",
            },
        )
        places = self._to_places(payload, city_code, city_name)
        self._cache[cache_key] = _CacheEntry(time.monotonic() + CACHE_TTL_SECONDS, tuple(places))
        return places

    async def photos(self, poi_id: str, limit: int = 5) -> list[dict]:
        """地点图片（F12）：place/detail 的 photos，缺失或失败时返回空列表。"""
        cache_key = ("photos", f"{poi_id}|{limit}")
        cached = self._cache.get(cache_key)
        if cached and cached.expires_at > time.monotonic():
            photos = getattr(cached, "photos", ())
            return [dict(item) for item in photos]

        data = await self._get(
            "/place/detail",
            {
                "key": self.settings.amap_api_key.get_secret_value(),
                "id": poi_id,
                "extensions": "all",
            },
        )
        pois = data.get("pois") or []
        raw = (pois[0].get("photos") if pois and isinstance(pois[0], dict) else []) or []
        result: list[dict] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            result.append({"title": str(item.get("title") or "").strip(), "url": url})
            if len(result) >= limit:
                break
        self._cache[cache_key] = _PhotosEntry(time.monotonic() + CACHE_TTL_SECONDS, tuple(result))
        return result

    async def _get(self, path: str, params: dict) -> dict:
        url = self.settings.amap_base_url.rstrip("/") + path
        try:
            response = await self.client.get(url, params=params, timeout=self.settings.timeout_seconds)
        except httpx.RequestError:
            raise ServiceError("DEPENDENCY_UNAVAILABLE", "Map service connection failed") from None
        if response.status_code >= 300:
            raise ServiceError("MAP_UNAVAILABLE", "Map service rejected the request")
        try:
            data = response.json()
        except ValueError:
            raise ServiceError("MAP_UNAVAILABLE", "Map service returned invalid JSON") from None
        if not isinstance(data, dict) or data.get("status") != "1":
            # 高德用 status/infocode 表达失败（如 10001 无效 Key、10003 超配额）
            if isinstance(data, dict) and str(data.get("infocode")) in ("10003", "10044", "10045"):
                raise ServiceError("MAP_UNAVAILABLE", "Map daily query limit reached", {"daily_limit": True})
            if isinstance(data, dict) and str(data.get("infocode")) == "10021":
                raise ServiceError("RATE_LIMITED", "Map query frequency limit reached")
            raise ServiceError("MAP_UNAVAILABLE", "Map service unavailable")
        return data

    def _to_places(self, payload: dict, city_code: str, city_name: str | None = None) -> list[Place]:
        prefix = city_prefix(city_code)
        places: list[Place] = []
        seen: set[str] = set()
        for item in payload.get("pois", []) or []:
            if not isinstance(item, dict):
                continue
            adcode = str(item.get("adcode", ""))
            location = str(item.get("location", ""))
            poi_id = str(item.get("id", ""))
            if not poi_id or poi_id in seen or not str(item.get("name") or "").strip():
                continue
            # 同城校验：优先用区县 adcode 前缀；高德 base 版可能不返回 adcode，
            # 此时退化为 cityname 精确匹配（跨城污染防线不能因此失效）。
            cityname = str(item.get("cityname", ""))
            if adcode:
                in_city = adcode.startswith(prefix)
            else:
                in_city = (bool(city_name) and cityname == city_name
                           and (city_code.endswith("00") or item.get("adname") == city_name))
            if not in_city:
                continue
            try:
                lng_text, lat_text = location.split(",")
                lng, lat = float(lng_text), float(lat_text)
            except (ValueError, AttributeError):
                continue
            if not (-180 <= lng <= 180 and -90 <= lat <= 90):
                continue
            seen.add(poi_id)
            places.append(
                Place(
                    poi_id=poi_id,
                    city_code=city_code,
                    name=str(item.get("name", "")).strip(),
                    address=str(item.get("address", "")).strip(),
                    lng=lng,
                    lat=lat,
                )
            )
        return places

    async def forecast(self, city_code: str, city_name: str | None = None) -> dict:
        """当日与未来 3 天预报；超出预报范围的日期由调用方降级处理。"""
        cache_key = (city_code, "weather|all")
        cached = self._cache.get(cache_key)
        if cached and cached.expires_at > time.monotonic():
            cached_payload = getattr(cached, "payload", None)
            if cached_payload is not None:
                return dict(cached_payload)

        data = await self._get(
            "/weather/weatherInfo",
            {"key": self.settings.amap_api_key.get_secret_value(), "city": city_code, "extensions": "all"},
        )
        forecasts = data.get("forecasts") or []
        if not forecasts:
            raise ServiceError("MAP_UNAVAILABLE", "Weather is unavailable for this city")
        cast = forecasts[0]
        days = []
        for item in cast.get("casts", []) or []:
            try:
                day_temp = int(item.get("daytemp"))
                night_temp = int(item.get("nighttemp"))
            except (TypeError, ValueError):
                continue
            days.append(
                {
                    "date": item.get("date"),
                    "day_weather": item.get("dayweather") or "",
                    "night_weather": item.get("nightweather") or "",
                    "day_temp_c": day_temp,
                    "night_temp_c": night_temp,
                    "day_wind": item.get("daywind") or "",
                    "day_power": item.get("daypower") or "",
                }
            )
        result = {
            "city_code": city_code,
            "city_name": cast.get("city") or city_name or "",
            "reporttime": cast.get("reporttime") or "",
            "days": days,
        }
        self._cache[cache_key] = _WeatherEntry(time.monotonic() + CACHE_TTL_SECONDS, result)
        return dict(result)

    async def direction(self, mode: str, origin: str, destination: str) -> dict:
        """两点间距离与耗时。mode 只支持 driving / walking（transit 需要更高权限）。"""
        if mode not in ("driving", "walking"):
            raise ServiceError("VALIDATION_ERROR", "Unsupported route mode")
        cache_key = ("route", f"{mode}|{origin}|{destination}")
        cached = self._cache.get(cache_key)
        if cached and cached.expires_at > time.monotonic():
            payload = getattr(cached, "payload", None)
            if payload is not None:
                return dict(payload)

        data = await self._get(
            f"/direction/{mode}",
            {"key": self.settings.amap_api_key.get_secret_value(),
             "origin": origin, "destination": destination},
        )
        paths = ((data.get("route") or {}).get("paths") or [])
        if not paths:
            raise ServiceError("MAP_UNAVAILABLE", "No route between the given points")
        first = paths[0]
        try:
            distance = int(first.get("distance"))
            duration = int(first.get("duration"))
        except (TypeError, ValueError):
            raise ServiceError("MAP_UNAVAILABLE", "Invalid route response") from None
        result = {
            "mode": mode,
            "origin": origin,
            "destination": destination,
            "distance_m": distance,
            "duration_s": duration,
        }
        self._cache[cache_key] = _DirectionEntry(time.monotonic() + CACHE_TTL_SECONDS, result)
        return dict(result)

    @classmethod
    def clear_cache(cls) -> None:
        cls._cache.clear()
