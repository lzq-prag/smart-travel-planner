import asyncio

import pytest

from app.adapters.dashscope import StructuredResult
from app.adapters.maps import Place
from app.errors import ServiceError
from app.schemas import Activity, BudgetItem, DayEditResult, ParsedRequirements, Plan, TripRequest
from app.services.ai import TravelAIService, validate_references


def objects():
    request = TripRequest(city_code="350100", days=2, people=2, budget_fen=300000)
    place = Place(poi_id="p1", city_code="350100", name="已核验地点", address="地址", lng=119.3, lat=26.1)
    acts = [Activity(activity_key=f"a{i}", day_index=i, order_index=1, kind="attraction", title="游玩",
                     poi_id="p1", start_time="09:00", end_time="10:30", duration_min=90,
                     evidence_ids=["e1"], transport_note="建议") for i in (1, 2)]
    plan = Plan(activities=acts, budget_items=[BudgetItem(day_index=1, category="transport",
                                                       amount_fen=2000, basis="全体成员估算")], warnings=[])
    return request, [place], plan


def test_same_city_and_evidence_are_required():
    req, places, plan = objects()
    validate_references(plan, req, places, {"e1"})
    places[0].city_code = "110100"
    with pytest.raises(ServiceError, match="cross-city"):
        validate_references(plan, req, places, {"e1"})


def test_unknown_evidence_is_dropped_with_warning():
    """证据引用属展示层元数据：未知引用被丢弃并写警告，不让整份行程失败。"""
    req, places, plan = objects()
    assert plan.activities[0].evidence_ids == ["e1"]
    validate_references(plan, req, places, set())
    assert plan.activities[0].evidence_ids == []
    assert any("证据引用" in item for item in plan.warnings)


def test_transport_mapping_still_rejected():
    req, places, plan = objects()
    plan.budget_items[0].activity_key = "a1"
    with pytest.raises(ServiceError, match="Transport"):
        validate_references(plan, req, places, {"e1"})


def test_edit_repairs_other_days_from_base():
    """模型若顺手改了其他天，服务端以基线还原，保证「只改一天」。"""
    req, places, plan = objects()
    changed = plan.model_copy(deep=True)
    changed.activities[1].title = "非法修改第二天"
    candidate = DayEditResult(plan=changed, replan_required=False, summary="修改")

    class FakeGenerator:
        async def generate(self, *args):
            return StructuredResult(candidate, ())

    result = asyncio.run(TravelAIService(FakeGenerator()).edit(req, plan, 1, "修改第一天", places, {"e1": {}}))
    edited = result.value.plan
    # 第二天被还原为基线内容，第一天保持不变
    assert edited.activities[1].title == "游玩"
    assert [a.title for a in edited.activities if a.day_index != 1] == [
        a.title for a in plan.activities if a.day_index != 1
    ]
    # 差异由服务端计算，模型自述被覆盖
    assert result.value.changed_activity_keys == []


def test_model_can_signal_global_replan_without_a_day_plan():
    req, places, plan = objects()

    class FakeGenerator:
        async def generate(self, *args):
            return StructuredResult(DayEditResult(plan=None, replan_required=True, summary="人数变化"), ())

    with pytest.raises(ServiceError) as exc:
        asyncio.run(TravelAIService(FakeGenerator()).edit(req, plan, 1, "另外一位朋友也来了", places, {}))
    assert exc.value.code == "REPLAN_REQUIRED"


def test_parse_missing_fields_must_match_actual_fields():
    with pytest.raises(ValueError):
        ParsedRequirements.model_validate({"fields": {}, "missing_fields": [], "conflicts": []})


def test_no_candidates_does_not_call_model():
    req, _, _ = objects()
    class ForbiddenGenerator:
        async def generate(self, *args):
            raise AssertionError("Must not call model without candidates")
    with pytest.raises(ServiceError) as error:
        asyncio.run(TravelAIService(ForbiddenGenerator()).generate(req, [], {}))
    assert error.value.code == "INSUFFICIENT_POIS"
