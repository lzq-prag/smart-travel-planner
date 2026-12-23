import asyncio
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock

from app.adapters.amap import city_prefix
from app.schemas import TripRequest
from app.services import cities, web_retrieval


def test_county_prefix_and_aliases():
    assert city_prefix("350782") == "350782"
    assert city_prefix("330100") == "3301"
    assert city_prefix("810000") == "81"
    assert cities.normalize("香江") == "香港特别行政区"
    assert cities.short("武夷山市") == "武夷山"


def test_web_sources_and_foreign_currency_conversion():
    date = datetime.now(timezone.utc).date().isoformat()
    data = {"search_info": {"search_results": [
        {"index": 1, "url": "https://example.org/ticket", "title": "Ticket"},
        {"index": 2, "url": "https://example.org/rate", "title": "Rate"},
    ]}, "choices": [{"message": {"content": json.dumps({"facts": [
        {"source_index": 1, "summary": "Ticket 100 MOP", "currency": "MOP", "amount_minor": 10000, "unit": "人"},
        {"source_index": 99, "summary": "invented source"},
    ], "exchange_rates": [{"source_index": 2, "currency": "MOP", "rate": "0.891", "rate_date": date}]})}}]}
    result = list(web_retrieval.sourced_evidence(data).values())
    assert len(result) == 2
    price = next(x for x in result if "web_price_reference" in x)["web_price_reference"]
    assert price["amount_fen"] == 8910
    assert price["fx_source_url"] == "https://example.org/rate"
    assert all(x["source_type"] == "web" and x["expires_at"] > x["fetched_at"] for x in result)
    assert all(x["snippet"] != "invented source" for x in result)


def test_web_cache_and_failure(monkeypatch):
    web_retrieval._cache.clear()
    post = AsyncMock(return_value=({"search_info": {"search_results": [{"index": 1, "url": "https://example.org/info"}]},
                                  "choices": [{"message": {"content": '{"facts":[{"source_index":1,"summary":"info"}]}'}}]}, None))
    monkeypatch.setattr(web_retrieval.DashScopeAdapter, "_post", post)
    request = TripRequest(city_code="810000", days=1, people=2, budget_fen=100000)
    class Settings:
        llm_model_name = "test"
    async def run():
        first = await web_retrieval.retrieve_web(Settings(), request, "香港")
        second = await web_retrieval.retrieve_web(Settings(), request, "香港")
        assert first == second and first[0]
        assert post.await_count == 1
        request.notes = "different"
        post.return_value = ({}, None)
        missing, warnings = await web_retrieval.retrieve_web(Settings(), request, "香港")
        assert not missing and warnings and post.await_count == 3
    asyncio.run(run())
    web_retrieval._cache.clear()



def test_unknown_destination_alias_resolves_without_invented_code(monkeypatch):
    from app.adapters.dashscope import StructuredResult
    from app.services import planning
    from app.schemas import ParsedFields
    parsed = planning.DestinationParse(fields=ParsedFields(days=2, people=2, budget_fen=200000),
                                       missing_fields=["city_code"], conflicts=[], destination=None)
    monkeypatch.setattr(planning, "load_settings", lambda: object())
    monkeypatch.setattr(planning, "_city_catalog", lambda: [])
    monkeypatch.setattr(planning.TravelAIService, "parse", AsyncMock(return_value=StructuredResult(parsed, ())))
    resolve = AsyncMock(return_value=[{"code":"440100", "name":"广州市", "enabled":True}])
    monkeypatch.setattr(planning, "resolve_city", resolve)
    result = asyncio.run(planning.parse_requirements("两个人去羊城玩两天，总预算2000元"))
    assert result.value.fields.city_code == "440100"
    assert not result.value.missing_fields
    resolve.assert_awaited_once_with("广州市")



def test_hong_kong_official_data_filters_invalid_coordinates():
    from app.services.hong_kong_places import parse_attractions
    source = '景点,地址,经纬度坐标\n星光大道,九龙尖沙咀,"22.29305N, 114.17435E"\n无坐标,地址,-\n外地,地址,"39.9N, 116.4E"'
    result = parse_attractions(source)
    assert len(result) == 1 and result[0].city_code == "810000"
    assert result[0].lng == 114.17435 and result[0].lat == 22.29305
