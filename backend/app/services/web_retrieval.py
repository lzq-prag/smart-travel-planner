"""One bounded, source-indexed search per request, shared by all alternatives."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
from time import monotonic, perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.adapters.dashscope import DashScopeAdapter
from app.config import Settings
from app.errors import ServiceError
from app.observability import log_event
from app.schemas import TripRequest

TTL = 3600
_cache: dict[tuple, tuple[float, dict]] = {}


class WebFact(BaseModel):
    source_index: int
    summary: str = Field(min_length=1, max_length=500)
    amount_minor: int | None = Field(default=None, ge=0, le=100000000)
    currency: Literal["CNY", "HKD", "MOP", "TWD"] | None = None
    unit: str | None = Field(default=None, max_length=80)


class ExchangeRate(BaseModel):
    currency: Literal["HKD", "MOP", "TWD"]
    source_index: int
    rate: Decimal = Field(gt=0, le=2)
    rate_date: date


class SearchFacts(BaseModel):
    facts: list[WebFact] = Field(max_length=8)
    exchange_rates: list[ExchangeRate] = Field(default_factory=list, max_length=3)


def sourced_evidence(data: dict) -> dict:
    sources = {}
    for item in (data.get("search_info") or {}).get("search_results", []):
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if isinstance(url, str) and urlsplit(url).scheme in ("https", "http") and urlsplit(url).hostname:
            sources[item.get("index")] = item
    try:
        result = SearchFacts.model_validate_json(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError, ValidationError):
        return {}
    now = datetime.now(timezone.utc)
    evidence = {}
    rates = {rate.currency: rate for rate in result.exchange_rates
             if rate.source_index in sources and 0 <= (now.date()-rate.rate_date).days <= 14}
    for fact in result.facts:
        if fact.source_index not in sources:
            continue
        source = sources[fact.source_index]
        meta = {"source_type":"web", "title": str(source.get("title") or "联网资料")[:200],
                "snippet": fact.summary, "source_url": source["url"],
                "fetched_at":now.isoformat(), "expires_at":(now+timedelta(seconds=TTL)).isoformat()}
        if fact.amount_minor is not None and fact.currency and fact.unit:
            rate = rates.get(fact.currency)
            price = {"original_amount_minor": fact.amount_minor, "original_currency": fact.currency, "unit": fact.unit}
            if fact.currency == "CNY":
                price["amount_fen"] = fact.amount_minor
            elif rate:
                price.update(amount_fen=int((Decimal(fact.amount_minor)*rate.rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
                             fx_rate=str(rate.rate),fx_date=rate.rate_date.isoformat(),fx_source_url=sources[rate.source_index]["url"])
                meta["snippet"] += (f"；按{price['fx_date']}汇率每{fact.currency}1元={rate.rate}人民币元，"
                                    f"折算约人民币{price['amount_fen']/100:.2f}元/{fact.unit}，仅供参考。")
                evidence[str(uuid4())] = {"source_type":"web","title":str(sources[rate.source_index].get("title") or "汇率来源")[:200],
                                          "snippet":f"{rate.rate_date}：1 {rate.currency} = {rate.rate} CNY（检索参考）",
                                          "source_url":sources[rate.source_index]["url"],"fetched_at":now.isoformat(),
                                          "expires_at":meta["expires_at"]}
            else:
                meta["snippet"] += "；无可用日期及来源的人民币汇率，金额仅保留原币。"
            meta["web_price_reference"] = price
        evidence[str(uuid4())] = meta
    return evidence


async def retrieve_web(settings: Settings, request: TripRequest, city_name: str) -> tuple[dict, list[str]]:
    key = (request.city_code, request.start_date, request.days, request.people, request.budget_fen, tuple(sorted(request.preferences)), request.notes)
    cached = _cache.get(key)
    if cached and cached[0] > monotonic():
        log_event("web_retrieval", cache_hit=True, elapsed_ms=0, sources=len(cached[1]))
        return cached[1], []
    started = perf_counter()
    prompt = (f"目的地：{city_name}，日期：{request.start_date or '未指定'}，行程{request.days}天、{request.people}人，全员人民币预算{request.budget_fen/100:.0f}元，偏好：{request.preferences}，补充需求：{request.notes}。"
              "只检索该目的地的景点开放/门票、特色餐饮、住宿、公共交通及近期变化。优先官方来源和明确日期；按预算优先检索相符档次的住宿间夜价、特色餐饮人均价及特色体验票价；"
              "价格保持原币和单位，不在摘要自行换算。若来源明确价格，另填 amount_minor（原币最小单位整数）、currency（CNY/HKD/MOP/TWD）、unit。"
              "如缺少可靠资料省略该事实。每条摘要只对应一个实际搜索结果的 index，"
              "只写来源中明确出现的事实，保留日期、币种、价格单位及适用条件，禁止自行估价、虚构评分。"
              "输出 JSON 对象，facts 为 source_index、summary 及可选价格字段的数组，最多8条；exchange_rates 可为空数组。")
    if request.city_code[:2] in ("71", "81", "82"):
        prompt += "如找到近14天人民币汇率，exchange_rates 每项包括 currency、source_index、rate（1原币对应人民币元）、rate_date（YYYY-MM-DD）。"
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = DashScopeAdapter(settings,client)
        for attempt in range(2):
            try:
                data, _ = await adapter._post("/chat/completions", {
                    "model":settings.llm_model_name,"messages":[{"role":"user","content":prompt}],
                    "enable_thinking":False,"enable_search":True,"search_options":{
                        "forced_search":True,"enable_source":True,"search_strategy":"turbo"},
                    "response_format":{"type":"json_object"},"max_tokens":1200}, 14 if attempt == 0 else 8)
                evidence = sourced_evidence(data)
                if evidence:
                    # Bound cache size; all entries expire after one hour.
                    if len(_cache) >= 128:
                        _cache.pop(next(iter(_cache)))
                    _cache[key] = (monotonic()+TTL,evidence)
                    log_event("web_retrieval",cache_hit=False,elapsed_ms=round((perf_counter()-started)*1000),sources=len(evidence),attempts=attempt+1)
                    return evidence, []
            except ServiceError as exc:
                if exc.code not in ("MODEL_TIMEOUT","DEPENDENCY_UNAVAILABLE","RATE_LIMITED"):
                    break
    log_event("web_retrieval",cache_hit=False,elapsed_ms=round((perf_counter()-started)*1000),sources=0,attempts=attempt+1)
    return {}, ["联网资料暂不可用或缺少可核验来源；仅使用可用的本地及地图资料，未确认的价格、营业时间和活动需出发前核实。"]
