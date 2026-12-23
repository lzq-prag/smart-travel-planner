"""编辑锁定的离线模型测试与真实数据库入队校验。"""
import asyncio
import json
from contextlib import contextmanager
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import auth_store, job_store, revision_store, security
from app.adapters.dashscope import StructuredResult
from app.adapters.maps import Place
from app.db import check_database, database_url
from app.errors import ServiceError
from app.main import app
from app.schemas import Activity, BudgetItem, DayEditResult, Plan, TripRequest
from app.services import editing
from app.services.ai import TIME_RULES, TravelAIService, apply_locked_activities, validate_references
from app.services.generation import _persist

REQUEST = TripRequest(city_code="350200", days=2, people=2, budget_fen=300000)
PLACES = [Place(poi_id="p", city_code="350200", name="公园", address="地址", lng=118, lat=24)]


def activity(key, order, hour=9, *, day=1, kind="free", poi=None):
    return Activity(activity_key=key, day_index=day, order_index=order, kind=kind, title=key,
                    poi_id=poi, start_time=f"{hour:02}:00" if kind != "stay" else None,
                    end_time=f"{hour+1:02}:00" if kind != "stay" else None, duration_min=60,
                    evidence_ids=[], transport_note="步行")


def cost(key, amount):
    return BudgetItem(day_index=1, activity_key=key, category="other" if key else "transport",
                      amount_fen=amount, basis="估算")


def original():
    return Plan(activities=[activity("park", 1, kind="attraction", poi="p"), activity("rest", 2, 12),
                            activity("hotel", 3, kind="stay"), activity("tomorrow", 1, day=2)],
                budget_items=[cost("park", 100), cost("hotel", 200), cost(None, 300)], warnings=[])


def test_empty_is_noop():
    plan = original()
    assert apply_locked_activities(plan, original(), 1, []) is plan


def test_restore_fields_and_costs():
    base = original()
    proposed = Plan(activities=[activity("park", 2, 15, kind="attraction", poi="unknown"),
                                activity("rest", 1, 11), *base.activities[2:]],
                    budget_items=[cost("park", 999), cost("park", 888), cost(None, 1), cost("rest", 20)],
                    warnings=["提示"])
    proposed.activities[0].title = "替换"
    result = apply_locked_activities(proposed, base, 1, ["park"])
    assert result.activities[0] == base.activities[0]
    assert result.activities[1].start_time.hour == 11
    assert result.activities[-1] == base.activities[-1]
    assert result.budget_items == [cost(None, 1), cost("rest", 20), cost("park", 100)]
    assert result.warnings == ["提示"]
    assert base == original()
    validate_references(result, REQUEST, PLACES, set())


def test_restore_deleted_and_sort_stay():
    base = original()
    proposed = Plan(activities=[activity("new", 7, 8), base.activities[-1]], budget_items=[], warnings=[])
    result = apply_locked_activities(proposed, base, 1, ["hotel", "park"])
    assert [(a.activity_key, a.order_index) for a in result.activities] == [
        ("new", 1), ("park", 2), ("hotel", 3), ("tomorrow", 1)]
    assert result.budget_items == base.budget_items[:2]
    assert base == original()
    validate_references(result, REQUEST, PLACES, set())


def test_missing_lock_rejected():
    with pytest.raises(ServiceError) as exc:
        apply_locked_activities(original(), original(), 1, ["tomorrow"])
    assert exc.value.code == "INVALID_PLAN"


def run_edit(proposal, **kwargs):
    fake = AsyncMock()
    fake.generate.return_value = StructuredResult(
        DayEditResult(plan=proposal, replan_required=False, summary="调整"), ())
    result = asyncio.run(TravelAIService(fake).edit(REQUEST, original(), 1, "减少步行", PLACES, {}, **kwargs))
    return result.value, fake.generate.await_args.args


def test_overlap_rejected_after_restoring_original():
    proposed = Plan(activities=[activity("new", 1, 9)], budget_items=[], warnings=[])
    with pytest.raises(ServiceError, match="Overlapping") as exc:
        run_edit(proposed, locked_activity_keys=["park"])
    assert exc.value.code == "INVALID_PLAN"


def test_prompt_unchanged_without_locks():
    base = original()
    _, args = run_edit(base)
    assert args == run_edit(base, locked_activity_keys=[])[1]
    assert args == run_edit(base, locked_activity_keys=None)[1]
    assert args[0] == (
        "判断用户是否明确要改变整趟旅行的城市、总人数或总天数。若是，replan_required=true 且 plan=null。"
        "若否，将 replan_required 设为 false，plan 只返回目标日的完整活动和费用。日程中提到其他城市、"
        "营业天数或餐厅座位，并不等于整体需求变化。沿用已有 activity_key，为新增活动创建唯一的 key。"
        "费用按全体成员人民币分估算，交通费独立列出，只引用本市候选和提供的证据。" + TIME_RULES)
    assert args[1] == json.dumps({
        "request": REQUEST.model_dump(mode="json"),
        "activities": [a.model_dump(mode="json") for a in base.activities[:3]],
        "budget_items": [b.model_dump(mode="json") for b in base.budget_items],
        "day_index": 1, "instruction": "减少步行", "places": [PLACES[0].model_dump()], "evidence": {},
    }, ensure_ascii=False)


def test_prompt_and_enforced_candidate():
    proposal = original()
    proposal.activities[0].title = "模型改写"
    proposal.activities[1] = activity("early", 2, 8)
    proposal.budget_items[0].amount_fen = 999
    result, args = run_edit(proposal, locked_activity_keys=["park"])
    assert "locked_activities 中的活动必须原样保留" in args[0]
    assert json.loads(args[1])["locked_activities"] == [original().activities[0].model_dump(mode="json")]
    assert result.plan.activities[1] == original().activities[0].model_copy(update={"order_index": 2})
    assert cost("park", 100) in result.plan.budget_items
    assert result.changed_activity_keys == ["early", "rest"]


@pytest.fixture
def confirmed(monkeypatch):
    if not asyncio.run(check_database()):
        pytest.skip("PostgreSQL 不可用")
    username = "lock_" + uuid4().hex[:10]
    owner = str(auth_store.create_user(username, security.hash_password(uuid4().hex))["id"])
    try:
        plan = original()
        plan.activities[0] = activity("park", 1)
        refs = _persist(REQUEST, owner, "厦门", plan, {})
        revision_store.confirm_revision(owner, refs["itinerary_id"], refs["revision_id"], None)
        monkeypatch.setenv("SESSION_SECRET", "test-secret")
        monkeypatch.setattr(auth_store, "find_session_user", lambda _: {"user_id": owner})
        client = TestClient(app, headers={"Origin": "http://testserver"})
        client.cookies.set("session", "test-session")
        token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
        # 保持任务未提交，避免后台 Worker 领取测试任务。
        with psycopg.connect(database_url()) as conn, conn.transaction(force_rollback=True):
            @contextmanager
            def connect():
                with conn.transaction():
                    yield conn

            monkeypatch.setattr(job_store, "_connect", connect)
            yield client, owner, refs, token, conn
    finally:
        auth_store.delete_user(username)


def test_edit_runner_persists_original_locked_activity_and_cost(confirmed, monkeypatch):
    _, owner, refs, _, conn = confirmed
    model_plan = original()
    model_plan.activities[0].title = "替换原安排"
    model_plan.budget_items[0].amount_fen = 9999
    adapter = Mock()
    adapter.generate = AsyncMock(return_value=StructuredResult(
        DayEditResult(plan=model_plan, replan_required=False, summary="调整"), ()))
    monkeypatch.setattr(editing, "DashScopeAdapter", lambda *_: adapter)
    monkeypatch.setattr(editing, "load_settings", Mock())
    monkeypatch.setattr(editing, "build_candidates", AsyncMock(return_value=[]))
    monkeypatch.setattr(editing, "retrieve", AsyncMock(return_value=Mock(chunks=[])))
    monkeypatch.setattr(editing, "enrich_photos", AsyncMock())
    payload = dict(itinerary_id=refs["itinerary_id"], base_revision_id=refs["revision_id"],
                   instruction="减少步行", day_index=1, locked_activity_keys=["park"])
    result = asyncio.run(editing.run_edit(payload, lambda _: None, owner, job_id=None))
    with conn.cursor() as cur:
        old = revision_store.load_plan(cur, refs["revision_id"])
        new = revision_store.load_plan(cur, result["revision_id"])
    assert new.activities[0] == old.activities[0]
    assert [b for b in new.budget_items if b.activity_key == "park"] == [cost("park", 100)]
    assert result["revision_id"] != refs["revision_id"]


@pytest.mark.parametrize("keys", [None, [], [" park ", "hotel"], ["tomorrow"], ["park", " park "],
                                  ["unknown"], ["  "], [1], ["a" * 65], [str(i) for i in range(11)]])
def test_edit_api(confirmed, keys):
    client, owner, refs, token, conn = confirmed
    body = {"base_revision_id": refs["revision_id"], "instruction": "减少步行", "scope": {"day_index": 1}}
    if keys is not None:
        body["locked_activity_keys"] = keys
    response = client.post(f"/api/v1/itineraries/{refs['itinerary_id']}/edits", json=body,
                           headers={"X-CSRF-Token": token, "Idempotency-Key": "locked-test"})
    rows = conn.execute("select input from jobs where owner_user_id=%s", (owner,)).fetchall()
    if keys not in (None, [], [" park ", "hotel"]):
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
        assert not rows
        return
    assert response.status_code == 202
    expected = dict(itinerary_id=refs["itinerary_id"], base_revision_id=refs["revision_id"],
                    instruction="减少步行", day_index=1)
    if keys:
        expected["locked_activity_keys"] = body["locked_activity_keys"] = ["park", "hotel"]
    else:
        body.pop("locked_activity_keys", None)
    assert rows == [(expected,)]
    assert job_store._retry_input("edit", expected) == {"itinerary_id": refs["itinerary_id"], "edit": body}
