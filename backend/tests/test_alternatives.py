"""多方案生成的离线测试及本地事务回归。"""
import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import auth_store, job_store, security
from app.adapters.dashscope import StructuredResult
from app.adapters.maps import Place
from app.db import check_database, database_url
from app.errors import ServiceError
from app.main import app
from app.schemas import Plan, TripRequest
from app.services import generation
from app.services.ai import TravelAIService
from app.services.alternatives import styles_for

REQUEST = TripRequest(city_code="350200", days=1, people=2, budget_fen=300000)
BODY = {"request": REQUEST.model_dump(mode="json")}


def plan():
    return Plan(activities=[dict(activity_key="a", day_index=1, order_index=1, kind="free",
                                 title="休息", start_time="10:00", end_time="11:00",
                                 duration_min=60, evidence_ids=[], transport_note="自由活动")],
                budget_items=[dict(day_index=1, category="transport", amount_fen=500, basis="公交")],
                warnings=["提示"])


def test_styles():
    assert [s["label"] for s in styles_for(2)] == ["省钱版", "轻松版"]
    assert [s["label"] for s in styles_for(3)] == ["省钱版", "轻松版", "舒适版"]
    with pytest.raises(ValueError):
        styles_for(1)


def test_prompt():
    fake = AsyncMock()
    fake.generate.return_value = StructuredResult(plan(), ())
    service = TravelAIService(fake)
    places = [Place(poi_id="p", city_code="350200", name="公园", address="地址", lng=118, lat=24)]
    instruction = styles_for(2)[0]["instruction"]
    for kwargs in ({}, {"variant_instruction": None}, {"variant_instruction": instruction}):
        asyncio.run(service.generate(REQUEST, places, {}, **kwargs))
    base, empty, styled = fake.generate.call_args_list
    assert base == empty
    assert styled.args[1:] == base.args[1:]
    assert styled.args[0].startswith(base.args[0])
    assert instruction in styled.args[0] and "不得违反" in styled.args[0]


def test_generation_rejects_over_budget_after_price_adjustment():
    oversized = plan()
    oversized.budget_items[0].amount_fen = REQUEST.budget_fen + 1
    fake = AsyncMock()
    fake.generate.return_value = StructuredResult(oversized, ())
    place = Place(poi_id="p", city_code="350200", name="公园", address="", lng=118, lat=24)
    with pytest.raises(ServiceError) as exc:
        asyncio.run(TravelAIService(fake).generate(REQUEST, [place], {}))
    assert exc.value.code == "INVALID_PLAN"


@pytest.mark.parametrize("failure_code", [None, "INVALID_MODEL_OUTPUT", "INVALID_PLAN", "MODEL_TIMEOUT"])
def test_parallel_selection(monkeypatch, failure_code):
    log = Mock()
    monkeypatch.setattr(generation, "log_event", log)
    instructions = [s["instruction"] for s in styles_for(3)]
    started = []

    async def one(instruction):
        index = instructions.index(instruction)
        started.append(index)
        await asyncio.sleep(0)
        assert len(started) >= 3
        if index == 2 and started.count(index) == 1 and failure_code:
            raise ServiceError(failure_code, "failed")
        return plan()

    call = generation._generate_variants(3, one, "job")
    if failure_code == "MODEL_TIMEOUT":
        with pytest.raises(ServiceError) as exc:
            asyncio.run(call)
        assert exc.value.code == failure_code
    else:
        assert [label for label, _ in asyncio.run(call)] == ["省钱版", "轻松版", "舒适版"]
        assert started == ([0, 1, 2, 2] if failure_code else [0, 1, 2])


def test_incomplete_generation_raises_even_with_two_valid_plans():
    instructions = [s["instruction"] for s in styles_for(3)]

    async def one(instruction):
        if instruction == instructions[2]:
            raise ServiceError("INVALID_MODEL_OUTPUT", "failed twice")
        return plan()

    with pytest.raises(ServiceError) as exc:
        asyncio.run(generation._generate_variants(3, one, "job"))
    assert exc.value.code == "INVALID_MODEL_OUTPUT"


def test_shared_inputs_and_enrichment(monkeypatch):
    candidates = AsyncMock(return_value=[])
    forecast = AsyncMock(return_value=(["小雨"], ["提示", "避雨"]))
    photos = AsyncMock()
    generate = AsyncMock(side_effect=[StructuredResult(plan(), ()) for _ in range(2)])
    persist = Mock(return_value={"variants": []})
    monkeypatch.setattr(generation, "_city_name", lambda _: "厦门")
    monkeypatch.setattr(generation, "_has_guides", lambda _: False)
    monkeypatch.setattr(generation, "load_settings", Mock())
    async def no_web(*args):
        return {}, []
    monkeypatch.setattr(generation, "retrieve_web", no_web)
    monkeypatch.setattr(generation, "build_candidates", candidates)
    monkeypatch.setattr(generation, "load_weather_advice", forecast)
    monkeypatch.setattr(generation, "enrich_photos", photos)
    monkeypatch.setattr(generation, "_persist_variants", persist)
    monkeypatch.setattr(TravelAIService, "generate", generate)
    stages = []
    asyncio.run(generation.run_generation(dict(BODY, alternatives=2), stages.append, "owner"))
    assert stages == ["retrieve_or_candidates", "generate", "validate", "persist"]
    candidates.assert_awaited_once()
    forecast.assert_awaited_once()
    photos.assert_awaited_once()
    assert photos.await_args.args[0] == [None, None]
    assert [c.kwargs["variant_instruction"] for c in generate.await_args_list] == [
        s["instruction"] for s in styles_for(2)]
    assert all(c.kwargs["weather_notes"] == ["小雨"] for c in generate.await_args_list)
    assert [p.warnings for _, p in persist.call_args.args[3]] == [["提示", "避雨"]] * 2


@pytest.mark.parametrize("count", [None, 2, 3, 0, 1, 4, "2", True])
def test_generate_payload_and_retry(monkeypatch, count):
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    monkeypatch.setattr(auth_store, "find_session_user", lambda _: {"user_id": "owner"})
    enqueue = Mock(return_value={"job_id": "job"})
    monkeypatch.setattr(job_store, "enqueue", enqueue)
    client = TestClient(app, headers={"Origin": "http://testserver"})
    client.cookies.set("session", "session-token")
    token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
    body = BODY if count is None else dict(BODY, alternatives=count)
    response = client.post("/api/v1/itineraries/generate", json=body,
                           headers={"X-CSRF-Token": token, "Idempotency-Key": "test-key"})
    if count in (None, 2, 3):
        assert response.status_code == 202
        assert enqueue.call_args.args[2] == body
        assert job_store._retry_input("generate", body) == body
    else:
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
        enqueue.assert_not_called()


def test_other_retry_inputs():
    assert job_store._retry_input("edit", dict(itinerary_id="i", base_revision_id="r",
                                             instruction="go", day_index=1)) == {
        "itinerary_id": "i", "edit": {"base_revision_id": "r", "instruction": "go", "scope": {"day_index": 1}}}
    assert job_store._retry_input("export", dict(itinerary_id="i", revision_id="r", format="ics")) == {
        "itinerary_id": "i", "export": {"revision_id": "r", "format": "ics"}}


def test_metadata_is_allowlisted():
    item = dict(label="省钱版", itinerary_id=str(uuid4()), revision_id=str(uuid4()))
    assert job_store._variant(dict(item, extra="hidden")) == item
    for invalid in (None, {}, dict(item, label=" "), dict(item, revision_id="bad"), dict(item, itinerary_id=1)):
        assert job_store._variant(invalid) is None


@pytest.fixture
def owner():
    if not asyncio.run(check_database()):
        pytest.skip("PostgreSQL 不可用")
    name = "alt_" + uuid4().hex[:10]
    user = auth_store.create_user(name, security.hash_password(uuid4().hex))
    try:
        yield str(user["id"])
    finally:
        auth_store.delete_user(name)


@pytest.mark.parametrize("mode", ["single", "multiple", "cancelled", "timeout", "stale"])
def test_atomic_persistence(owner, mode):
    payload = BODY if mode == "single" else dict(BODY, alternatives=2)
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        def submit(data):
            return job_store.enqueue_in_transaction(cur, owner, "generate", data, "alternative-key")["job_id"]

        job = submit(payload)
        assert submit(payload) == job
        with pytest.raises(ServiceError) as exc:
            submit(dict(BODY, alternatives=3))
        assert exc.value.code == "IDEMPOTENCY_CONFLICT"
        cur.execute("""update jobs set status='running', attempt=1, heartbeat_at=now() - make_interval(secs => %s),
                       deadline_at=now() + make_interval(secs => %s) where id=%s""",
                    (3600 if mode == "stale" else 0, -1 if mode == "timeout" else 120, job))
    if mode == "cancelled":
        job_store.cancel(owner, job)
    items = [("省钱版", plan()), ("轻松版", plan())]
    if mode == "single":
        result = generation._persist(REQUEST, owner, "厦门", plan(), {}, job)
        assert set(result) == {"itinerary_id", "revision_id"}
    elif mode == "multiple":
        result = generation._persist_variants(REQUEST, owner, "厦门", items, {}, job)
        assert len(result["variants"]) == 2
        assert result["revision_id"] == result["variants"][0]["revision_id"]
    else:
        with pytest.raises(ServiceError) as exc:
            generation._persist_variants(REQUEST, owner, "厦门", items, {}, job)
        assert exc.value.code == "MODEL_TIMEOUT"
        result = None
    assert job_store.get_for_owner(owner, job)["result"] == result
    with psycopg.connect(database_url()) as conn:
        rows = conn.execute("""select i.status, r.status, r.total_fen from itineraries i
                               left join revisions r on r.itinerary_id=i.id where i.owner_user_id=%s""",
                            (owner,)).fetchall()
        assert rows == [("draft", "candidate", 500)] * {"single": 1, "multiple": 2}.get(mode, 0)
        meta = conn.execute("select result_meta from jobs where id=%s", (job,)).fetchone()[0]
        assert meta == (result or {}).get("variants")
