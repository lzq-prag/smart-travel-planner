"""F04/F05 时段规则：设计文档 9.4 的四条约束与同日不交叠。

规则：attraction/meal/free 必须有起止时间、end>start、duration_min 等于差值、不得跨午夜；
stay 起止均为 null；同日不得交叠。
"""
import json

import pytest
from pydantic import ValidationError

from app.adapters.maps import Place
from app.errors import ServiceError
from app.schemas import Activity, Plan, TripRequest
from app.services.ai import validate_references


def activity(key, day, order, start=None, end=None, kind="attraction", duration=90):
    return Activity(
        activity_key=key,
        day_index=day,
        order_index=order,
        kind=kind,
        title="游玩",
        poi_id="p1",
        start_time=start,
        end_time=end,
        duration_min=duration,
        evidence_ids=["e1"],
        transport_note="步行",
    )


def plan_with(activities):
    return Plan(activities=activities, budget_items=[], warnings=[])


def request_and_places():
    request = TripRequest(city_code="350100", days=2, people=2, budget_fen=300000)
    places = [Place(poi_id="p1", city_code="350100", name="已核验地点", address="地址", lng=119.3, lat=26.1)]
    return request, places


def test_attraction_without_time_is_rejected():
    with pytest.raises(ValidationError, match="require start and end time"):
        activity("a1", 1, 1)


def test_stay_must_not_carry_time():
    with pytest.raises(ValidationError, match="Stay must not carry"):
        activity("a1", 1, 1, "09:00", "11:00", kind="stay", duration=120)


def test_stay_without_time_is_valid():
    stay = activity("a1", 1, 1, kind="stay", duration=600)
    assert stay.start_time is None and stay.duration_min == 600


def test_duration_must_match_range():
    with pytest.raises(ValidationError, match="duration_min must equal"):
        activity("a1", 1, 1, "09:00", "11:00", duration=90)  # 实际 120 分钟


def test_end_must_be_after_start():
    with pytest.raises(ValidationError, match="after start"):
        activity("a1", 1, 1, "11:00", "11:00", duration=60)


def test_json_strings_are_accepted_in_strict_mode():
    """模型返回的是 JSON 字符串，strict 校验也必须接受 HH:MM。"""
    payload = {
        "activity_key": "a1",
        "day_index": 1,
        "order_index": 1,
        "kind": "attraction",
        "title": "三坊七巷",
        "poi_id": "p1",
        "start_time": "09:00",
        "end_time": "11:00",
        "duration_min": 120,
        "evidence_ids": ["e1"],
        "transport_note": "步行",
    }
    parsed = Activity.model_validate_json(json.dumps(payload), strict=True)
    assert parsed.start_time.hour == 9 and parsed.end_time.hour == 11


def test_overlap_on_same_day_is_rejected():
    request, places = request_and_places()
    plan = plan_with([
        activity("a1", 1, 1, "09:00", "11:00", duration=120),
        activity("a2", 1, 2, "10:30", "12:00", duration=90),
        activity("a3", 2, 1, "09:00", "10:00", duration=60),
    ])
    with pytest.raises(ServiceError) as error:
        validate_references(plan, request, places, {"e1"})
    assert error.value.code == "INVALID_PLAN"
    assert "Overlapping" in str(error.value)


def test_touching_and_other_days_are_allowed():
    request, places = request_and_places()
    plan = plan_with([
        activity("a1", 1, 1, "09:00", "11:00", duration=120),
        activity("a2", 1, 2, "11:00", "12:00", duration=60),   # 首尾相接
        activity("a3", 2, 1, "10:30", "12:00", duration=90),   # 另一天，时刻重叠无妨
    ])
    validate_references(plan, request, places, {"e1"})


def test_stay_does_not_participate_in_overlap():
    request, places = request_and_places()
    plan = plan_with([
        activity("a1", 1, 1, "09:00", "11:00", duration=120),
        activity("hotel", 1, 2, kind="stay", duration=600),   # 无起止时间
        activity("a2", 1, 3, "10:30", "12:00", duration=90),
        activity("a4", 2, 1, "09:00", "10:00", duration=60),
    ])
    with pytest.raises(ServiceError, match="Overlapping"):
        validate_references(plan, request, places, {"e1"})  # 冲突在 a1 与 a2 之间
