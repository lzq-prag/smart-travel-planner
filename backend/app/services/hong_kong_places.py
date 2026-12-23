"""Hong Kong government open-data fallback when Amap place search is unavailable."""
import csv
import io
import re
from hashlib import sha256

import httpx

from app.adapters.amap import AmapAdapter
from app.adapters.maps import Place
from app.config import Settings
from app.errors import ServiceError

PROVIDER = "hk_cstb"
SOURCE_URL = "https://www.tourism.gov.hk/datagovhk/major_attractions/major_attractions_info_sc.csv"
SOURCE_NAME = "香港文化体育及旅游局公开景点资料"


def parse_attractions(content: str) -> list[Place]:
    places = []
    for row in csv.DictReader(io.StringIO(content)):
        name, address = (row.get("景点") or "").strip(), (row.get("地址") or "").strip()
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)N\s*,\s*(\d+(?:\.\d+)?)E\s*", row.get("经纬度坐标") or "")
        if not name or not address or address == "-" or not match:
            continue
        lat, lng = map(float, match.groups())
        if not (22.1 <= lat <= 22.6 and 113.8 <= lng <= 114.5):
            continue
        ident = sha256(f"{name}|{address}".encode()).hexdigest()[:24]
        places.append(Place(poi_id=ident,city_code="810000",name=name,address=address,lng=lng,lat=lat))
    return places


async def fetch_places(settings: Settings, limit: int) -> list[Place]:
    async with httpx.AsyncClient(trust_env=False, timeout=8) as client:
        try:
            response = await client.get(SOURCE_URL, follow_redirects=True)
            response.raise_for_status()
            places = parse_attractions(response.content.decode("utf-8-sig"))[:min(limit,40)]
            if not places:
                return []
            coordinates = "|".join(f"{p.lng:.6f},{p.lat:.6f}" for p in places)
            result = await AmapAdapter(settings,client)._get("/assistant/coordinate/convert", {
                "key":settings.amap_api_key.get_secret_value(),"locations":coordinates,"coordsys":"gps"})
            converted = result.get("locations", "").split(";")
            if len(converted) != len(places):
                return []
            for place, coordinate in zip(places, converted, strict=True):
                lng, lat = map(float, coordinate.split(","))
                if not (22.1 <= lat <= 22.6 and 113.8 <= lng <= 114.5):
                    return []
                place.lng, place.lat = lng, lat
            return places
        except (httpx.HTTPError, UnicodeError, ValueError, AttributeError, ServiceError):
            return []
