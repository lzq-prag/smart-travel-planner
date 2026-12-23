"""revision_store 真实数据库测试：候选写入、确认切换、放弃、逻辑删除、导出记录。

数据库不可用时自动跳过；每个用例结束删除用户，级联清理行程与版本。
"""
import asyncio
import uuid
from datetime import time

import pytest
import psycopg
from psycopg.types.json import Json

from app import auth_store, itinerary_store, job_store, revision_store, security
from app.db import check_database, database_url
from app.errors import ServiceError
from app.schemas import Activity, BudgetItem, Plan, TripRequest


def _db_available() -> bool:
    try:
        return asyncio.run(check_database())
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_available(), reason="PostgreSQL 不可用")


REQUEST = TripRequest(city_code="350200", days=2, people=2, budget_fen=300000, preferences=[])


def _plan(poi_id: str, evidence_ids: list[str] | None = None) -> Plan:
    return Plan(
        activities=[Activity(activity_key="a1", day_index=1, order_index=1, kind="attraction",
                             title="测试景点", poi_id=poi_id, start_time=time(9, 0),
                             end_time=time(11, 0), duration_min=120,
                             evidence_ids=evidence_ids or [], transport_note="")],
        budget_items=[BudgetItem(day_index=1, category="ticket", amount_fen=10000, basis="测试",
                                 activity_key="a1")],
        warnings=[],
    )


@pytest.fixture
def env():
    username = f"rev_{uuid.uuid4().hex[:8]}"
    user = auth_store.create_user(username, security.hash_password("demo-password-1"))
    itinerary_id = uuid.uuid4()
    base_id = uuid.uuid4()
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select id from pois where city_code = %s limit 1", (REQUEST.city_code,))
        row = cur.fetchone()
        poi_id = str(row[0]) if row else None
        cur.execute(
            """insert into itineraries (id, owner_user_id, title, city_code, status)
               values (%s, %s, '测试行程', '350200', 'draft')""",
            (itinerary_id, user["id"]),
        )
        cur.execute(
            """insert into revisions (id, itinerary_id, revision_no, status, request_snapshot, total_fen)
               values (%s, %s, 1, 'candidate', %s, 0)""",
            (base_id, itinerary_id, Json(REQUEST.model_dump(mode="json"))),
        )
    yield {"user": user, "itinerary_id": str(itinerary_id), "base_id": str(base_id), "poi_id": poi_id}
    auth_store.delete_user(username)


def test_confirm_then_new_candidate(env):
    if not env["poi_id"]:
        pytest.skip("pois 为空，无法构造活动")
    first = revision_store.confirm_revision(env["user"]["id"], env["itinerary_id"], env["base_id"], None)
    assert first == env["base_id"]

    new_id = revision_store.create_candidate(
        env["itinerary_id"], env["base_id"], REQUEST, _plan(env["poi_id"]), {}, "改为室内活动", day_index=1
    )
    details = itinerary_store.get_revision(env["user"]["id"], env["itinerary_id"], new_id)
    assert details["edit_diff"]["day_index"] == 1
    assert details["edit_diff"]["added_activity_keys"] == ["a1"]
    assert details["edit_diff"]["budget_delta_fen"] == 10000
    assert details["budget"]["items"][0]["activity_key"] == "a1"
    current = revision_store.confirm_revision(env["user"]["id"], env["itinerary_id"], new_id, env["base_id"])
    assert current == new_id

    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select status from revisions where id = %s", (env["base_id"],))
        assert cur.fetchone()[0] == "rejected"
        cur.execute("select current_revision_id, status from itineraries where id = %s", (env["itinerary_id"],))
        row = cur.fetchone()
        assert str(row[0]) == new_id and row[1] == "confirmed"


def test_stale_candidate_cannot_replace_current_revision(env):
    if not env["poi_id"]:
        pytest.skip("需要同城 POI")
    owner, itinerary, base = env["user"]["id"], env["itinerary_id"], env["base_id"]
    revision_store.confirm_revision(owner, itinerary, base, None)
    args = (itinerary, base, REQUEST, _plan(env["poi_id"]), {}, "候选")
    old_candidate = revision_store.create_candidate(*args)
    applied = revision_store.create_candidate(*args)
    revision_store.confirm_revision(owner, itinerary, applied, base)
    with pytest.raises(ServiceError) as error:
        revision_store.confirm_revision(owner, itinerary, old_candidate, applied)
    assert error.value.code == "VERSION_CONFLICT"
    with pytest.raises(ServiceError) as error:
        revision_store.check_edit_scope(owner, itinerary, base, 1)
    assert error.value.code == "VERSION_CONFLICT"


def test_cancelled_edit_rolls_back_candidate(env):
    if not env["poi_id"]:
        pytest.skip("需要同城 POI")
    owner, itinerary, base = env["user"]["id"], env["itinerary_id"], env["base_id"]
    revision_store.confirm_revision(owner, itinerary, base, None)
    job_id = job_store.enqueue(owner, "edit", {}, "cancel-atomic")["job_id"]
    job_store.cancel(owner, job_id)
    with pytest.raises(ServiceError):
        revision_store.create_candidate(itinerary, base, REQUEST, _plan(env["poi_id"]), {},
                                        "取消", owner_user_id=owner, day_index=1, job_id=job_id)
    items, total = itinerary_store.list_revisions(owner, itinerary, 1, 20)
    assert total == 1 and items[0]["id"] == base
    assert job_store.get_for_owner(owner, job_id)["status"] == "cancelled"


def test_old_wrong_city_and_broken_source_are_hidden_in_detail_and_export(env):
    owner, itinerary, base = env["user"]["id"], env["itinerary_id"], env["base_id"]
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select id from pois where city_code <> %s limit 1", (REQUEST.city_code,))
        wrong_place = cur.fetchone()
        if not wrong_place:
            pytest.skip("需要一个异地 POI")
        cur.execute(
            """insert into activities (id, revision_id, activity_key, day_index, order_index, kind,
                                       poi_id, title, start_time, end_time, duration_min, evidence_ids)
               values (%s, %s, 'old', 1, 1, 'attraction', %s, '旧地点', '09:00', '10:00', 60, %s)""",
            (uuid.uuid4(), base, wrong_place[0], Json([str(uuid.uuid4())])),
        )
    detail = itinerary_store.get_revision(owner, itinerary, base)
    activity = detail["days"][0]["activities"][0]
    assert activity["place"] is None and activity["poi_id"] is None and activity["evidence_ids"] == []
    assert "待核验" in activity["title"]
    exported = revision_store.load_revision_full(owner, itinerary, base)
    assert exported["activities"][0][3] == activity["title"]
    assert exported["warnings"] == detail["warnings"]
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select poi_id, jsonb_array_length(evidence_ids) from activities where revision_id = %s",
                    (base,))
        assert cur.fetchone() == (wrong_place[0], 1)


def test_candidate_rewrites_base_evidence_reference(env):
    """基线证据的键是 evidence.id，写候选版本时必须还原成原始 chunk_id。"""
    if not env["poi_id"]:
        pytest.skip("pois 为空，无法构造活动")
    revision_store.confirm_revision(env["user"]["id"], env["itinerary_id"], env["base_id"], None)
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select id from chunks limit 1")
        chunk = cur.fetchone()
        if not chunk:
            pytest.skip("chunks 为空，无法构造攻略证据")
        evidence_id = uuid.uuid4()
        cur.execute(
            """insert into evidence (id, revision_id, chunk_id, source_type, snapshot, fetched_at)
               values (%s, %s, %s, 'guide', %s, now())""",
            (evidence_id, env["base_id"], chunk[0], Json({"title": "测试攻略"})),
        )
    plan = _plan(env["poi_id"], [str(evidence_id)])
    evidence = revision_store.evidence_of_revision(env["base_id"])
    new_id = revision_store.create_candidate(
        env["itinerary_id"], env["base_id"], REQUEST, plan, evidence, "保留攻略证据"
    )
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select chunk_id from evidence where revision_id = %s and source_type = 'guide'", (new_id,))
        assert cur.fetchone()[0] == chunk[0]


def test_confirm_conflict_on_stale_expected(env):
    with pytest.raises(ServiceError) as error:
        revision_store.confirm_revision(env["user"]["id"], env["itinerary_id"], env["base_id"],
                                        str(uuid.uuid4()))
    assert error.value.code == "VERSION_CONFLICT"


def test_cannot_confirm_confirmed_revision_twice(env):
    revision_store.confirm_revision(env["user"]["id"], env["itinerary_id"], env["base_id"], None)
    with pytest.raises(ServiceError) as error:
        revision_store.confirm_revision(env["user"]["id"], env["itinerary_id"], env["base_id"], env["base_id"])
    assert error.value.code == "VERSION_CONFLICT"


def test_discard_confirmed_revision_is_rejected(env):
    revision_store.confirm_revision(env["user"]["id"], env["itinerary_id"], env["base_id"], None)
    with pytest.raises(ServiceError) as error:
        revision_store.delete_revision_candidate(env["user"]["id"], env["itinerary_id"], env["base_id"])
    assert error.value.code == "VERSION_CONFLICT"


def test_discard_candidate_then_repeat_is_idempotent(env):
    if not env["poi_id"]:
        pytest.skip("pois 为空，无法构造活动")
    revision_store.confirm_revision(env["user"]["id"], env["itinerary_id"], env["base_id"], None)
    new_id = revision_store.create_candidate(
        env["itinerary_id"], env["base_id"], REQUEST, _plan(env["poi_id"]), {}, "候选"
    )
    assert revision_store.delete_revision_candidate(env["user"]["id"], env["itinerary_id"], new_id) == "deleted"
    # 契约：重复放弃视为成功（幂等）
    assert revision_store.delete_revision_candidate(env["user"]["id"], env["itinerary_id"], new_id) == "already"


def test_soft_delete_then_hidden(env):
    assert revision_store.soft_delete_itinerary(env["user"]["id"], env["itinerary_id"]) is True
    assert revision_store.soft_delete_itinerary(env["user"]["id"], env["itinerary_id"]) is False
    assert revision_store.list_exports(env["user"]["id"], env["itinerary_id"]) is None


def test_export_requires_confirmed_revision(env):
    with pytest.raises(ServiceError) as error:
        revision_store.create_export(env["user"]["id"], env["itinerary_id"], env["base_id"], "markdown")
    assert error.value.code == "VALIDATION_ERROR"


def test_export_records_lifecycle(env):
    revision_store.confirm_revision(env["user"]["id"], env["itinerary_id"], env["base_id"], None)
    export_id = revision_store.create_export(env["user"]["id"], env["itinerary_id"], env["base_id"], "markdown")
    items = revision_store.list_exports(env["user"]["id"], env["itinerary_id"])
    assert len(items) == 1 and items[0]["status"] == "queued" and items[0]["download_url"] is None

    revision_store.mark_export_ready(export_id, f"{export_id}.md")
    items = revision_store.list_exports(env["user"]["id"], env["itinerary_id"])
    assert items[0]["status"] == "ready"
    assert items[0]["download_url"] == f"/api/v1/exports/{export_id}/download"


@pytest.mark.parametrize("confirmed", [False, True])
def test_variant_cleanup_only_deletes_unconfirmed_drafts(env, confirmed):
    owner, itinerary = env["user"]["id"], env["itinerary_id"]
    if confirmed:
        revision_store.confirm_revision(owner, itinerary, env["base_id"], None)
    assert revision_store.soft_delete_itinerary(owner, itinerary, draft_only=True) is not confirmed
    assert bool(itinerary_store.get_revision(owner, itinerary, env["base_id"])) is confirmed


def test_locked_diff_ignores_only_renumbering(env):
    owner, itinerary, base = env["user"]["id"], env["itinerary_id"], env["base_id"]
    revision_store.confirm_revision(owner, itinerary, base, None)
    first = _plan(env["poi_id"])
    first.activities[0].kind = "free"
    first.activities[0].poi_id = None
    first.budget_items = []
    original = revision_store.create_candidate(itinerary, base, REQUEST, first, {}, "原安排", day_index=1)
    revision_store.confirm_revision(owner, itinerary, original, base)
    first.activities[0].order_index = 2
    first.activities.insert(0, first.activities[0].model_copy(update={
        "activity_key": "breakfast", "title": "早餐", "order_index": 1,
        "start_time": time(7), "end_time": time(9),
    }))
    new = revision_store.create_candidate(itinerary, original, REQUEST, first, {}, "加早餐", day_index=1)
    def diff():
        return itinerary_store.get_revision(owner, itinerary, new)["edit_diff"]

    assert diff()["updated_activity_keys"] == ["a1"]
    with psycopg.connect(database_url()) as conn:
        conn.execute("""insert into jobs (id, owner_user_id, type, status, input, request_hash,
                                         idempotency_key, result_ref)
                        values (%s, %s, 'edit', 'succeeded', %s, %s, 'lock-diff', %s)""",
                     (uuid.uuid4(), owner, Json({"day_index": 1, "base_revision_id": original,
                      "locked_activity_keys": ["a1"]}), "a" * 64, new))
    assert diff()["added_activity_keys"] == ["breakfast"]
    assert diff()["updated_activity_keys"] == []
    assert diff()["locked_activity_keys"] == ["a1"]
    with psycopg.connect(database_url()) as conn:
        conn.execute("update activities set title='修改内容' where revision_id=%s and activity_key='a1'", (new,))
    assert diff()["updated_activity_keys"] == ["a1"]


def test_history_filters_and_sorts_before_pagination(env):
    owner = env["user"]["id"]
    revision_store.confirm_revision(owner, env["itinerary_id"], env["base_id"], None)
    ids = {}
    for city, date in [("350100", "2027-01-01"), ("350100", "2027-03-01"), ("350200", "2027-02-01")]:
        itinerary_id, revision_id = uuid.uuid4(), uuid.uuid4()
        snapshot = REQUEST.model_dump(mode="json") | {"city_code": city, "start_date": date}
        with psycopg.connect(database_url()) as conn:
            conn.execute("""insert into itineraries (id, owner_user_id, title, city_code, status)
                           values (%s,%s,'分页测试',%s,'draft')""", (itinerary_id, owner, city))
            conn.execute("""insert into revisions (id, itinerary_id, revision_no, status, request_snapshot, total_fen)
                           values (%s,%s,1,'candidate',%s,0)""", (revision_id, itinerary_id, Json(snapshot)))
        revision_store.confirm_revision(owner, str(itinerary_id), str(revision_id), None)
        ids[date] = str(itinerary_id)

    first, total = itinerary_store.list_itineraries(owner, 1, 1, "350100", "latest")
    second, total2 = itinerary_store.list_itineraries(owner, 2, 1, "350100", "latest")
    earliest, _ = itinerary_store.list_itineraries(owner, 1, 1, "350100", "earliest")
    assert total == total2 == 2
    assert first[0]["id"] == ids["2027-03-01"]
    assert second[0]["id"] == earliest[0]["id"] == ids["2027-01-01"]
