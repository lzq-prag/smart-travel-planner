"""核验并缓存价格目录地点；不把搜索结果的价格当作报价。运行 python -m scripts.sync_price_places。"""
import asyncio
import httpx

from app.adapters.amap import AmapAdapter
from app.config import load_settings
from app.poi_store import upsert_places
from app.services.price_catalog import active_records, catalog_places, matches


async def main():
    city = "350100"
    records = active_records(city)
    known = catalog_places(city)
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = AmapAdapter(load_settings(), client)
        for record in records:
            if any(matches(record, place) for place in known):
                continue
            try:
                places = await adapter.search_places(city, record.poi_names[0], offset=8, city_name="福州市")
                candidates = [place for place in places if matches(record, place)]
                if len(candidates) == 1:
                    upsert_places(candidates)
                    known.extend(candidates)
                    print("verified", record.id, candidates[0].name)
                else:
                    print("unmatched", record.id, [p.name for p in places[:3]])
            except Exception as exc:
                print("unavailable", record.id, getattr(exc, "code", type(exc).__name__))
            await asyncio.sleep(.45)
    found = catalog_places(city)
    print("matched", sum(any(matches(record,p) for p in found) for record in records), "/", len(records))


if __name__ == "__main__":
    asyncio.run(main())
