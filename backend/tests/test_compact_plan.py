import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.adapters.dashscope import DashScopeAdapter, StructuredResult
from app.adapters.maps import Place
from app.errors import ServiceError
from app.schemas import TripRequest
from app.services import generation
from app.services.ai import TravelAIService
from app.services.compact_plan import CompactPlanGenerator, PlanRows


def sample():
    return {
        "activities": [
            [1, "attraction", "参观", "P1", "09:00", "10:30", 90, ["P1", "G1"], "步行", 8000, "双人"],
            [1, "meal", "午餐", None, "11:00", "12:00", 60, [], "步行", 9000, "双人"],
            [1, "stay", "入住", None, None, None, 30, [], "公交", 20000, "一间"],
            [2, "free", "海边散步", None, "09:00", "10:00", 60, [], "步行", 0, "免费"],
        ],
        "daily": [[1, "transport", 1000, "公交"], [2, "other", 500, "寄存"]],
        "warnings": ["提醒"],
    }


def generate(rows):
    class Provider:
        async def generate(self, system, user, schema):
            payload = json.loads(user)
            assert schema is PlanRows
            assert "轻松" in system and payload["weather"] == ["小雨"]
            assert payload["places"]["P1"]["name"] == "公园"
            assert payload["evidence"] == {"G1": ["厦门", "风景"]}
            assert "参考总额80000分" in system
            assert "long-id" not in user
            return StructuredResult(schema.model_validate_json(json.dumps(rows), strict=True), ())

    service = TravelAIService(CompactPlanGenerator(Provider()))
    request = TripRequest(city_code="350200", days=2, people=2, budget_fen=100000)
    place = Place(poi_id="long-id", name="公园", address="地址", lng=118.1, lat=24.5, city_code="350200")
    evidence = {"long-id": {"source_type": "map"},
                "guide-id": {"source_type": "guide", "title": "厦门", "snippet": "风景"}}
    return asyncio.run(service.generate(request, [place], evidence,
                                        weather_notes=["小雨"], variant_instruction="轻松")).value


def test_restore_references_and_daily_amounts():
    plan = generate(sample())
    assert plan.activities[0].poi_id == "long-id"
    assert plan.activities[0].evidence_ids == ["long-id", "guide-id"]
    assert [a.order_index for a in plan.activities] == [1, 2, 3, 1]
    assert [b.category for b in plan.budget_items] == ["ticket", "food", "stay", "other", "transport", "other"]
    assert [b.activity_key for b in plan.budget_items] == [a.activity_key for a in plan.activities] + [None, None]
    assert sum(b.amount_fen for b in plan.budget_items) == 38500
    assert plan.warnings == ["提醒"]


def test_schedule_rows_are_ordered_by_time_before_writing():
    rows = sample()
    rows["activities"] = [rows["activities"][2], rows["activities"][1],
                          rows["activities"][0], rows["activities"][3]]
    plan = generate(rows)
    assert [a.kind for a in plan.activities] == ["attraction", "meal", "stay", "free"]
    assert [b.amount_fen for b in plan.budget_items[:4]] == [8000, 9000, 20000, 0]


@pytest.mark.parametrize("column,value", [(6, 80), (9, -1), (9, "8000"), (4, None), (1, "unknown")])
def test_malformed_rows_fail_inside_adapter_validation(column, value):
    rows = sample()
    rows["activities"][0][column] = value
    with pytest.raises(ValidationError):
        generate(rows)


@pytest.mark.parametrize("poi", [None, "P100", "G1"])
def test_unverified_attraction_fails(poi):
    rows = sample()
    rows["activities"][0][3] = poi
    with pytest.raises(ServiceError) as exc:
        generate(rows)
    assert exc.value.code == "INVALID_PLAN"


@pytest.mark.parametrize("repaired,limit", [(True, 1), (False, 1), (False, 0)])
def test_missing_attraction_uses_only_existing_repair_budget(repaired, limit):
    from types import SimpleNamespace

    settings = SimpleNamespace(total_timeout_seconds=90, timeout_seconds=60,
                               repair_attempts=limit, llm_model_name="test", temperature=0)
    adapter = DashScopeAdapter(settings, None)
    prompts = []

    async def post(path, body, timeout):
        prompts.append(body["messages"][-1]["content"])
        rows = sample()
        if len(prompts) == 1 or not repaired:
            rows["activities"][0][3] = None
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(rows)}}]}, None

    adapter._post = post
    result = asyncio.run(adapter.generate("system", "request", PlanRows))
    assert len(result.calls) == len(prompts) == limit + 1
    if limit:
        assert "attraction 第4列" in prompts[1]
    assert result.value.plan.activities[0].poi_id == ("P1" if repaired else None)


def test_overlap_still_rejected():
    rows = sample()
    rows["activities"][1][4:6] = ["10:00", "11:00"]
    with pytest.raises(ServiceError) as exc:
        generate(rows)
    assert exc.value.code == "INVALID_PLAN"


def test_cancel_guides_when_places_fail(monkeypatch):
    started, stopped = asyncio.Event(), asyncio.Event()

    async def guides(_):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async def places(_):
        await asyncio.wait_for(started.wait(), timeout=2)
        raise ServiceError("DEPENDENCY_UNAVAILABLE", "map")

    monkeypatch.setattr(generation, "load_settings", lambda: None)
    monkeypatch.setattr(generation, "_city_name", lambda _: "厦门")
    monkeypatch.setattr(generation, "_guide_evidence", guides)
    async def no_web(*args):
        return {}, []
    monkeypatch.setattr(generation, "retrieve_web", no_web)
    monkeypatch.setattr(generation, "build_candidates", places)
    persist = AsyncMock()
    monkeypatch.setattr(generation, "enrich_photos", persist)
    payload = {"request": {"city_code": "350200", "days": 2, "people": 2, "budget_fen": 100000}}
    with pytest.raises(ServiceError) as exc:
        asyncio.run(generation.run_generation(payload, lambda _: None, "owner"))
    assert exc.value.code == "DEPENDENCY_UNAVAILABLE" and stopped.is_set()
    persist.assert_not_awaited()


def test_stay_overnight_minutes_normalized_to_check_in():
    rows = sample()
    rows["activities"][2][6] = 1441
    assert generate(rows).activities[2].duration_min == 30


def test_requested_landmark_warning_distinguishes_missing_candidate_and_omission():
    request = TripRequest(city_code="350100", days=2, people=2, budget_fen=100000,
                          preferences=["闽江夜景", "上下杭", "烟台山"], notes="不去烟台山")
    targets = generation.requested_landmarks(request)
    assert set(targets) == {"闽江夜游", "上下杭"}
    place = Place(poi_id="p", city_code="350100", name="上下杭历史文化街区", address="", lng=119.3, lat=26)
    plan = generate(sample())
    generation.landmark_warnings(plan, [place], targets)
    assert any("上下杭" in warning and "已获得同城候选" in warning for warning in plan.warnings)
    assert any("闽江夜游" in warning and "未匹配" in warning for warning in plan.warnings)



def test_overlap_repair_hint_identifies_day_and_conflicting_time():
    rows = sample()
    rows["activities"][1][4:6] = ["10:00", "11:00"]
    candidate = PlanRows.model_validate_json(json.dumps(rows), strict=True)
    assert "第1天活动时段重叠" in candidate.repair_hint()
    assert "10:00" in candidate.repair_hint()
