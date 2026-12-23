"""生成编排（F04/F05）：候选/检索 → 模型 → 校验 → 落库。

阶段通过回调上报，Worker 把它写进 jobs.stage，前端轮询即可看到真实进度。
预算一律由服务端按 budget_items 明细求和，不使用模型给的总数（设计文档 9.4）。
"""
import asyncio
import json
from uuid import uuid4

import httpx
import psycopg
from psycopg.types.json import Json

from app import job_store
from app.budget_text import plan_warnings
from app.adapters.dashscope import DashScopeAdapter
from app.config import load_settings
from app.db import database_url
from app.errors import ServiceError
from app.observability import log_event
from app.services.alternatives import styles_for
from app.schemas import Plan, TripRequest
from app.services.ai import TravelAIService
from app.services.candidates import DEFAULT_QUERIES, build_candidates as search_candidates
from app.services.compact_plan import CompactPlanGenerator
from app.plan_writer import write_plan
from app.services.place_photos import enrich_photos
from app.services.price_catalog import active_records, catalog_places, evidence_for
from app.services.retrieval import retrieve
from app.services.weather import load_weather_advice
from app.services.web_retrieval import retrieve_web
from app.services import hong_kong_places
from app.poi_store import official_hk_ids
from app.budget_text import budget_guidance

EVIDENCE_SNIPPET_CHARS = 240
FUZHOU_LANDMARKS = {
    "三坊七巷": ("三坊七巷", "南后街"),
    "上下杭": ("上下杭", "上杭路", "下杭路"),
    "烟台山": ("烟台山",),
    "西湖公园": ("西湖公园", "福州西湖"),
    "闽江夜游": ("闽江夜游", "闽江夜景", "闽江游船"),
    "福道": ("福道", "福州城市森林步道"),
    "鼓山": ("鼓山",),
}


def requested_landmarks(request: TripRequest) -> dict[str, tuple[str, ...]]:
    if request.city_code != "350100":
        return {}
    text = " ".join([*request.preferences, request.notes])
    return {name: aliases for name, aliases in FUZHOU_LANDMARKS.items()
            if any(alias in text for alias in aliases)
            and not any(prefix + alias in text for alias in aliases for prefix in ("不去", "不要去", "避开"))}


def landmark_warnings(plan: Plan, places, targets) -> None:
    names = {place.poi_id: place.name for place in places}
    visited = [names.get(a.poi_id, "") for a in plan.activities if a.kind == "attraction"]
    for name, aliases in targets.items():
        if any(alias in place for alias in aliases for place in visited):
            continue
        if any(alias in place for alias in aliases for place in names.values()):
            reason = "已获得同城候选，但本方案未排入，请核对日期、时段及剩余费用后调整。"
        else:
            reason = "本次地图候选中未匹配到可核验地点，暂无法安排。"
        plan.warnings.append(f"指定景点{name}：{reason}")


def _city_name(city_code: str) -> str:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select name from cities where code = %s", (city_code,))
        row = cur.fetchone()
    return row[0] if row else city_code


def _has_guides(city_code: str) -> bool:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            """select exists(select 1 from documents
                              where city_code = %s and status = 'active')""",
            (city_code,),
        )
        return bool(cur.fetchone()[0])


async def build_candidates(city_code: str, requested=()):
    extras = ("当地美食", "酒店")
    if city_code == "350100":
        extras = ("烟台山", "闽江夜游", "闽菜", "福州香格里拉")
    keywords = tuple(dict.fromkeys((*DEFAULT_QUERIES, *requested, *extras)))
    return await search_candidates(city_code, keywords=keywords)


def _query_text(request: TripRequest) -> str:
    parts = [*request.preferences, request.notes]
    text = " ".join(part for part in parts if part).strip()
    return (text or "景点 美食 行程") + " 住宿 餐饮 市内交通 消费"


async def _guide_evidence(request: TripRequest) -> dict[str, dict]:
    evidence: dict[str, dict] = {}
    if await asyncio.to_thread(_has_guides, request.city_code):
        chunks = await retrieve(request.city_code, _query_text(request), limit=14)
        # 同一次向量查询中保留主题相关性，并为有核验日期的费用依据留出位置。
        verified = [c for c in chunks.chunks if "核验 20" in c.content]
        costs = [c for c in verified if any(word in c.content.splitlines()[0]
                 for word in ("住宿", "品质餐饮", "夜游船", "市内交通"))]
        selected = list(dict.fromkeys([*chunks.chunks[:2], *costs, *verified, *chunks.chunks]))[:8]
        for chunk in selected:
            evidence[chunk.chunk_id] = {
                "source_type": "guide",
                "title": chunk.document_title,
                "snippet": chunk.content.split("https://")[0][:EVIDENCE_SNIPPET_CHARS],
                "source_url": chunk.content.split()[-1] if "核验 20" in chunk.content and
                              chunk.content.split()[-1].startswith("https://") else None,
            }
    return evidence


async def run_generation(payload: dict, on_stage, owner_user_id: str, *, job_id: str | None = None,
                         attempt: int = 1) -> dict:
    """返回首套行程及版本引用，多方案另含 variants。失败抛 ServiceError 由 Worker 记录错误码。"""
    settings = load_settings()
    request = TripRequest.model_validate(payload["request"])
    targets = requested_landmarks(request)
    guidance = budget_guidance(request.model_dump(), "")
    quality_queries = ()
    if request.city_code != "350100" and request.days > 1 and guidance["style"] != "budget" and guidance["stay_nightly_all_rooms_fen"] >= 80000 * ((request.people+1)//2):
        quality_queries = ("四星级酒店", "地方特色餐厅")
    city_name = await asyncio.to_thread(_city_name, request.city_code)

    on_stage("retrieve_or_candidates")
    # 地图查询与攻略召回独立。高德天气仍排在地点之后，避免瞬间增加同一服务的并发。
    guides = asyncio.create_task(_guide_evidence(request))
    online = asyncio.create_task(retrieve_web(settings, request, city_name))
    try:
        requested = (*targets, *quality_queries)
        places = (await build_candidates(request.city_code, requested) if requested
                  else await build_candidates(request.city_code))
        weather_notes, weather_warnings = await load_weather_advice(request, job_id=job_id)
        try:
            evidence = await guides
        except ServiceError:
            evidence = {}
            weather_warnings.append("本地攻略检索暂不可用，已继续使用其他可核验资料。")
        web_evidence, web_warnings = await online
        evidence.update(web_evidence)
        weather_warnings = [*weather_warnings, *web_warnings]
        if active_records(request.city_code):
            priced_places = await asyncio.to_thread(catalog_places, request.city_code)
            known = {p.poi_id for p in places}
            places.extend(p for p in priced_places if p.poi_id not in known)
            evidence.update(evidence_for(request, places))
    finally:
        for task in (guides, online):
            if not task.done():
                task.cancel()
        await asyncio.gather(guides, online, return_exceptions=True)

    official = await asyncio.to_thread(official_hk_ids, [p.poi_id for p in places]) if request.city_code == "810000" else set()
    if official:
        weather_warnings.append("高德地点检索暂不可用，景点采用香港文化体育及旅游局公开资料；营业时间、价格、餐饮及住宿请以出行前核实为准。")
    for place in places:
        evidence[place.poi_id] = {
            "source_type": "map",
            "title": place.name,
            "snippet": f"{hong_kong_places.SOURCE_NAME}：{place.address}" if place.poi_id in official else place.address,
            "source_url": hong_kong_places.SOURCE_URL if place.poi_id in official else None,
        }

    on_stage("generate")
    count = payload.get("alternatives")
    if count in (2, 3):
        async def generate_one(instruction):
            async with httpx.AsyncClient(trust_env=False) as client:
                service = TravelAIService(CompactPlanGenerator(DashScopeAdapter(settings, client)))
                generated = await service.generate(
                    request, places, evidence, weather_notes=weather_notes,
                    variant_instruction=instruction,
                )
                return generated.value

        items = await _generate_variants(count, generate_one, job_id)
        for _, plan in items:
            landmark_warnings(plan, places, targets)
            if weather_warnings:
                plan.warnings = list(dict.fromkeys([*plan.warnings, *weather_warnings]))
        on_stage("validate")
        await enrich_photos([a.poi_id for _, plan in items for a in plan.activities], settings)
        on_stage("persist")
        return await asyncio.to_thread(
            _persist_variants, request, owner_user_id, city_name, items, evidence, job_id, attempt
        )


    async with httpx.AsyncClient(trust_env=False) as client:
        service = TravelAIService(CompactPlanGenerator(DashScopeAdapter(settings, client)))
        retried = False
        try:
            generated = await service.generate(request, places, evidence, weather_notes=weather_notes)
        except ServiceError as exc:
            retried = True
            if exc.code not in ("INVALID_PLAN", "INVALID_MODEL_OUTPUT"):
                raise
            log_event("single_plan_retry", job_id=job_id, code=exc.code)
            generated = await service.generate(request, places, evidence, weather_notes=weather_notes,
                                               variant_instruction="严格检查所有费用分项求和不得超过总预算；宁可减少收费活动。")
        total = sum(item.amount_fen for item in generated.value.budget_items)
        target = guidance["recommended_total_fen"]
        if (not retried and guidance["style"] != "budget" and target-total >= 100000 and total < target*0.75
                and quality_queries):
            stay_total = sum(item.amount_fen for item in generated.value.budget_items if item.category == "stay")
            nights = request.days-1
            instruction = (f"上一方案全员估算{total/100:.0f}元，参考目标{target/100:.0f}元。"
                           "选择实际可用的品质住宿、特色餐饮及体验，尽可能接近参考预算；仅有依据才安排付费活动，"
                           "不能只提高原活动金额。价格未知明确标为预算预留。")
            user_text = " ".join([request.notes,*request.preferences])
            quotes = [meta["price_quote"] for meta in evidence.values() if "price_quote" in meta
                      and meta["price_quote"]["category"] == "stay"]
            candidates = [(q, total-stay_total+q["total_fen"]*nights) for q in quotes
                          if q["total_fen"]*nights > stay_total]
            candidates = [(q,new_total) for q,new_total in candidates if new_total <= request.budget_fen
                          and abs(new_total-target) < abs(total-target)]
            if candidates and not any(phrase in user_text for phrase in ("指定","已订","已预订","必须住","不住宿","无需住宿")):
                quote, new_total = min(candidates,key=lambda pair:abs(pair[1]-target))
                instruction += f"有来源的备选住宿为{quote['name']}，全员参考{quote['total_fen']/100:.2f}元/晚，优先围绕其位置重新安排路线和餐饮，实际价格须下单核对。"
            try:
                alternative = await service.generate(request, places, evidence, weather_notes=weather_notes,
                    variant_instruction=instruction)
                original_sites = {(a.kind,a.poi_id) for a in generated.value.activities if a.poi_id}
                new_sites = {(a.kind,a.poi_id) for a in alternative.value.activities if a.poi_id}
                if new_sites != original_sites and sum(item.amount_fen for item in alternative.value.budget_items) > total:
                    generated = alternative
            except ServiceError:
                pass
    plan: Plan = generated.value
    landmark_warnings(plan, places, targets)
    if weather_warnings:
        plan.warnings = list(dict.fromkeys([*plan.warnings, *weather_warnings]))

    # validate_references 已在 TravelAIService.generate 内执行（POI 同城、证据引用、时段、预算科目）
    on_stage("validate")
    await enrich_photos([activity.poi_id for activity in plan.activities], settings)

    on_stage("persist")
    result = await asyncio.to_thread(
        _persist, request, owner_user_id, city_name, plan, evidence, job_id, attempt
    )
    return result


async def _generate_variants(count, generate_one, job_id) -> list[tuple[str, Plan]]:
    styles = styles_for(count)
    results = await asyncio.gather(
        *(generate_one(style["instruction"]) for style in styles), return_exceptions=True
    )
    # 成功必须与用户请求的方案数量一致。仅补生成校验失败的方案，
    # 避免丢掉已完成方案或者将不完整结果作为成功任务提交。
    retry_indices = []
    for index, (style, result) in enumerate(zip(styles, results, strict=True)):
        if isinstance(result, ServiceError):
            log_event("variant_failed", job_id=job_id, style=style["key"], code=result.code)
            if result.code in ("INVALID_MODEL_OUTPUT", "INVALID_PLAN"):
                retry_indices.append(index)
        elif isinstance(result, BaseException):
            raise result
    if retry_indices:
        retries = await asyncio.gather(
            *(generate_one(styles[index]["instruction"] + (
                " 上一结果出现同日活动时段交叠，请按起止时间顺序重新安排全部用餐及景点，保留交通缓冲。"
                if "Overlapping activities" in str(results[index]) else
                " 上一方案总费用超出预算，请减少收费项目并逐项重新求和。"
                if "Estimated expenses exceed" in str(results[index]) else "")) for index in retry_indices),
            return_exceptions=True,
        )
        for index, result in zip(retry_indices, retries, strict=True):
            results[index] = result
            if isinstance(result, ServiceError):
                log_event("variant_failed", job_id=job_id, style=styles[index]["key"], code=result.code)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return [(style["label"], plan) for style, plan in zip(styles, results, strict=True)]


def _insert_draft(cur, request: TripRequest, owner_user_id: str, title: str,
                  plan: Plan, evidence: dict) -> dict:
    itinerary_id = uuid4()
    revision_id = uuid4()
    cur.execute(
        """insert into itineraries (id, owner_user_id, title, city_code, status)
           values (%s, %s, %s, %s, 'draft')""",
        (itinerary_id, owner_user_id, title, request.city_code),
    )
    cur.execute(
        """insert into revisions (id, itinerary_id, revision_no, status,
                                  request_snapshot, summary, total_fen, warnings)
           values (%s, %s, 1, 'candidate', %s, '', 0, %s)""",
        (revision_id, itinerary_id, Json(request.model_dump(mode="json")), Json(plan_warnings(request.days, plan))),
    )
    total_fen = write_plan(cur, str(revision_id), plan, evidence, request)
    cur.execute("update revisions set total_fen = %s where id = %s", (total_fen, revision_id))
    return {"itinerary_id": str(itinerary_id), "revision_id": str(revision_id)}


def _persist(request: TripRequest, owner_user_id: str, city_name: str, plan: Plan,
             evidence: dict, job_id: str | None = None, attempt: int = 1) -> dict:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        result = _insert_draft(cur, request, owner_user_id, f"{city_name} {request.days} 天行程", plan, evidence)
        if job_id is not None:
            job_store.commit_result(cur, job_id, result["revision_id"], attempt)
    return result


def _persist_variants(request: TripRequest, owner_user_id: str, city_name: str,
                      items: list[tuple[str, Plan]], evidence: dict, job_id: str | None,
                      attempt: int = 1) -> dict:
    variants = []
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        for label, plan in items:
            title = f"{city_name} {request.days} 天行程 · {label}"
            refs = _insert_draft(cur, request, owner_user_id, title, plan, evidence)
            variants.append({"label": label, **refs})
        first = variants[0]
        if job_id is not None:
            job_store.commit_result(cur, job_id, first["revision_id"], attempt)
            cur.execute("update jobs set result_meta = %s where id = %s", (Json(variants), job_id))
    return {"itinerary_id": first["itinerary_id"], "revision_id": first["revision_id"], "variants": variants}
