from datetime import date
from app.adapters.maps import Place
from app.schemas import Plan, TripRequest
from app.services.price_catalog import active_records, apply_catalog, evidence_for, load_catalog, prompt_quotes
from app.budget_text import budget_guidance
from app.services.ai import validate_references

TODAY = date(2026, 12, 20)


def fixtures():
    request = TripRequest(city_code="350100", days=3, people=2, budget_fen=500000,
                          start_date=TODAY, preferences=["历史文化"])
    records = load_catalog("350100")
    ids = ["hotel_shangri", "food_antailou", "ticket_cruise_classic"]
    places = [Place(poi_id=r.id, city_code=r.city_code, name=r.poi_names[0], address="",
                    lng=119.3, lat=26.08) for r in records if r.id in ids]
    return request, places, evidence_for(request, places, today=TODAY)


def test_catalog_validation_currency_and_restrictions():
    records = load_catalog("350100")
    assert len(records) >= 33
    assert len(active_records("350100", TODAY)) == 29
    assert not active_records("350100", date(2027, 6, 1))
    assert not load_catalog("../data")
    assert all(record.source_url.scheme == "https" for record in records)
    assert all(record.quantity(3) == 2 for record in records if record.unit == "room_night")
    assert all(not r.planning_enabled for r in records if r.quote_kind == "restricted")
    assert sum(r.category == "food" for r in records) >= 10


def test_snapshot_price_replaces_model_numbers_and_restores_overnight():
    request, places, evidence = fixtures()
    activities = [
        dict(activity_key="d1a1", day_index=1, order_index=1, kind="meal", title="安泰楼午餐",
             poi_id="food_antailou", start_time="12:00", end_time="13:00", duration_min=60,
             evidence_ids=[], transport_note="步行"),
        dict(activity_key="d1a2", day_index=1, order_index=2, kind="stay", title="福州香格里拉住宿",
             poi_id="hotel_shangri", duration_min=30, evidence_ids=[], transport_note="入住"),
        dict(activity_key="d2a1", day_index=2, order_index=1, kind="attraction", title="闽江经典夜游成人票",
             poi_id="ticket_cruise_classic", start_time="19:00", end_time="20:00", duration_min=60,
             evidence_ids=[], transport_note="步行"),
        dict(activity_key="d3a1", day_index=3, order_index=1, kind="free", title="返程",
             start_time="10:00", end_time="11:00", duration_min=60, evidence_ids=[], transport_note="自由"),
    ]
    plan = Plan(activities=activities, budget_items=[
        dict(day_index=1, activity_key="d1a1", category="food", amount_fen=100, basis="估价"),
        dict(day_index=1, activity_key="d1a2", category="stay", amount_fen=100, basis="估价"),
        dict(day_index=2, activity_key="d2a1", category="ticket", amount_fen=100, basis="估价"),
    ], warnings=[])
    apply_catalog(plan, request, places, evidence, budget_guidance(request.model_dump(), ""))
    by_key = {b.activity_key:b.amount_fen for b in plan.budget_items}
    assert by_key["d1a1"] == 19600
    assert by_key["d1a2"] == by_key["d2a2"] == 51600
    assert by_key["d2a1"] == 25600
    assert any(a.day_index == 2 and a.kind == "stay" for a in plan.activities)
    validate_references(Plan.model_validate(plan.model_dump()),request,places,set(evidence))
    aliases = {p.poi_id:f"P{i}" for i,p in enumerate(places,1)}
    rows, recommended = prompt_quotes(evidence, aliases, request.model_dump(), budget_guidance(request.model_dump(), ""))
    assert all(alias in rows for values in recommended.values() for alias in values)


def test_budget_rebalance_preserves_two_sourced_room_nights():
    request, places, _ = fixtures()
    request.budget_fen = 65000
    cheaper = next(r for r in load_catalog("350100") if r.id == "hotel_tituo")
    places.append(Place(poi_id=cheaper.id, city_code="350100", name=cheaper.poi_names[0],
                        address="", lng=119.3, lat=26.08))
    evidence = evidence_for(request, places, today=TODAY)
    plan = Plan(activities=[
        dict(activity_key="d1a1", day_index=1, order_index=1, kind="stay", title="福州香格里拉住宿",
             poi_id="hotel_shangri", duration_min=30, evidence_ids=[], transport_note="入住"),
        dict(activity_key="d2a1", day_index=2, order_index=1, kind="free", title="自由活动",
             start_time="10:00", end_time="11:00", duration_min=60, evidence_ids=[], transport_note="自由"),
        dict(activity_key="d3a1", day_index=3, order_index=1, kind="free", title="返程",
             start_time="10:00", end_time="11:00", duration_min=60, evidence_ids=[], transport_note="自由"),
    ], budget_items=[dict(day_index=1, activity_key="d1a1", category="stay", amount_fen=20000, basis="估价")], warnings=[])
    apply_catalog(plan, request, places, evidence, budget_guidance(request.model_dump(), ""))
    stays = [a for a in plan.activities if a.kind == "stay"]
    assert [a.day_index for a in stays] == [1, 2]
    assert {a.poi_id for a in stays} == {cheaper.id}
    assert sum(b.amount_fen for b in plan.budget_items) == cheaper.amount_fen * 2


def test_free_visit_does_not_receive_ticket_quote():
    request, places, evidence = fixtures()
    plan = Plan(activities=[
        dict(activity_key="a", day_index=1, order_index=1, kind="attraction", title="江边散步",
             poi_id="ticket_cruise_classic", start_time="19:00", end_time="20:00", duration_min=60,
             evidence_ids=["price:ticket_cruise_classic"], transport_note="步行")
    ], budget_items=[dict(day_index=1,activity_key="a",category="ticket",amount_fen=0,basis="免费")],warnings=[])
    apply_catalog(plan, request, places, evidence, budget_guidance(request.model_dump(), ""))
    assert plan.budget_items[0].amount_fen == 0 and not plan.activities[0].evidence_ids


def test_comfort_upgrade_uses_real_higher_price_with_nearby_poi():
    request, places, evidence = fixtures()
    records = load_catalog("350100")
    for name in ["hotel_mindu", "food_wenru"]:
        r = next(r for r in records if r.id==name)
        places.append(Place(poi_id=r.id,city_code=r.city_code,name=r.poi_names[0],address="",lng=119.3,lat=26.08))
    evidence = evidence_for(request,places,today=TODAY)
    request = request.model_copy(update={"notes":"预算偏好：优先提升体验"})
    plan = Plan(activities=[
        dict(activity_key="a",day_index=1,order_index=1,kind="stay",title="香格里拉",poi_id="hotel_shangri",duration_min=30,evidence_ids=[],transport_note="入住"),
        dict(activity_key="b",day_index=2,order_index=1,kind="stay",title="香格里拉",poi_id="hotel_shangri",duration_min=30,evidence_ids=[],transport_note="入住"),
        dict(activity_key="c",day_index=3,order_index=1,kind="meal",title="安泰楼午餐",poi_id="food_antailou",start_time="12:00",end_time="13:00",duration_min=60,evidence_ids=[],transport_note="步行")
    ],budget_items=[
        dict(day_index=1,activity_key="a",category="stay",amount_fen=51600,basis="估价"),
        dict(day_index=2,activity_key="b",category="stay",amount_fen=51600,basis="估价"),
        dict(day_index=3,activity_key="c",category="food",amount_fen=19600,basis="估价")
    ],warnings=[])
    apply_catalog(plan,request,places,evidence,budget_guidance(request.model_dump(),""))
    assert [a.poi_id for a in plan.activities]==["hotel_mindu","hotel_mindu","food_wenru"]
    assert sum(b.amount_fen for b in plan.budget_items) == 2*69414 + 63600
    validate_references(Plan.model_validate(plan.model_dump()),request,places,set(evidence))

def test_edit_budget_mapping_requests_repair():
    from app.schemas import DayEditResult
    result = DayEditResult.model_validate({
        "replan_required": False, "summary": "修改",
        "plan": {"activities": [{"activity_key":"a","day_index":2,"order_index":1,
                  "kind":"meal","title":"午餐","start_time":"12:00","end_time":"13:00",
                  "duration_min":60,"evidence_ids":[],"transport_note":"步行"}],
                 "budget_items":[{"day_index":2,"activity_key":"a","category":"ticket",
                  "amount_fen":10000,"basis":"估价"}],"warnings":[]}})
    assert "类别不匹配" in result.repair_hint()
    result.plan.budget_items[0].category = "food"
    assert result.repair_hint() is None



def test_harbin_balanced_source_recommendation_and_seasonal_filter():
    records = load_catalog("230100")
    places = [Place(poi_id=r.id,city_code="230100",name=r.poi_names[0],address=r.address_terms[0] if r.address_terms else "",
                    lng=126.5,lat=45.8) for r in records]
    request = TripRequest(city_code="230100",days=2,people=2,budget_fen=500000)
    winter = date(2026,12,23)
    evidence = evidence_for(request,places,today=winter)
    guidance = budget_guidance(request.model_dump(),"")
    rows, recommended = prompt_quotes(evidence,{p.poi_id:f"P{i}" for i,p in enumerate(places,1)},request.model_dump(),guidance)
    assert rows[recommended["stay"][0]][1] == "哈尔滨富力丽思卡尔顿酒店"
    assert {r[1] for r in rows.values() if r[2]=="ticket"} == {"哈尔滨冰雪大世界标准成人票", "第39届太阳岛雪博会标准票"}
    summer_request = request.model_copy(update={"start_date":date(2027,7,1)})
    summer = evidence_for(summer_request,places,today=winter)
    assert all(e["price_quote"]["category"] != "ticket" for e in summer.values())
