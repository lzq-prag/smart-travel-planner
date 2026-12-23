"""Worker 单元测试：阶段上报、成功/失败落库、取消中止。全部打桩，不连库不调模型。"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import app.worker as worker_module
from app.errors import ServiceError
from app.worker import Worker


def make_job(deadline_seconds: float = 60, *, attempt: int = 1, job_type: str = "generate"):
    return {
        "job_id": "job-1",
        "owner_user_id": "user-1",
        "type": job_type,
        "attempt": attempt,
        "input": {"request": {"city_code": "350200"}},
        "deadline_at": datetime.now(timezone.utc) + timedelta(seconds=deadline_seconds),
    }


@pytest.fixture
def store(monkeypatch):
    calls = {"stages": [], "runner_job_id": None, "failed": None, "cancelled": False,
             "requeued": [], "requeue_success": True, "events": []}
    monkeypatch.setattr(worker_module.job_store, "claim", lambda: make_job())
    monkeypatch.setattr(worker_module.job_store, "is_cancelled", lambda job_id: calls["cancelled"])
    monkeypatch.setattr(
        worker_module.job_store, "update_stage", lambda job_id, stage, attempt: calls["stages"].append(stage) or True
    )
    monkeypatch.setattr(
        worker_module.job_store,
        "finish_failure",
        lambda job_id, code, attempt: calls.__setitem__("failed", (job_id, code)) or True,
    )
    monkeypatch.setattr(worker_module.job_store, "requeue",
                        lambda job_id, attempt: calls["requeued"].append(job_id) or calls["requeue_success"])
    monkeypatch.setattr(worker_module, "log_event",
                        lambda event, **fields: calls["events"].append((event, fields)))
    return calls


def test_success_reports_stages_and_finishes(monkeypatch, store):
    async def fake_generation(payload, on_stage, owner_user_id, *, job_id, attempt):
        for stage in ("retrieve_or_candidates", "generate", "validate", "persist"):
            on_stage(stage)
        store["runner_job_id"] = job_id
        return {"itinerary_id": "i-1", "revision_id": "r-1"}

    monkeypatch.setattr(worker_module, "run_generation", fake_generation)
    processed = asyncio.run(Worker().run_once())
    assert processed is True
    assert store["stages"] == ["retrieve_or_candidates", "generate", "validate", "persist"]
    assert store["runner_job_id"] == "job-1"
    assert store["failed"] is None


def test_service_error_marks_failure(monkeypatch, store):
    async def fake_generation(payload, on_stage, owner_user_id, *, job_id, attempt):
        raise ServiceError("INVALID_MODEL_OUTPUT", "bad output")

    monkeypatch.setattr(worker_module, "run_generation", fake_generation)
    asyncio.run(Worker().run_once())
    assert store["failed"] == ("job-1", "INVALID_MODEL_OUTPUT")
    assert store["requeued"] == []


def test_unexpected_error_marks_internal(monkeypatch, store):
    async def fake_generation(payload, on_stage, owner_user_id, *, job_id, attempt):
        raise RuntimeError("boom")

    monkeypatch.setattr(worker_module, "run_generation", fake_generation)
    asyncio.run(Worker().run_once())
    assert store["failed"] == ("job-1", "INTERNAL_ERROR")
    assert store["requeued"] == []


def test_cancelled_job_aborts_without_result(monkeypatch, store):
    store["cancelled"] = True

    async def fake_generation(payload, on_stage, owner_user_id, *, job_id, attempt):
        on_stage("retrieve_or_candidates")
        store["runner_job_id"] = job_id
        return {"itinerary_id": "i-1", "revision_id": "r-1"}

    monkeypatch.setattr(worker_module, "run_generation", fake_generation)
    asyncio.run(Worker().run_once())
    assert store["runner_job_id"] is None
    assert store["failed"] is None
    assert store["requeued"] == []


def test_expired_deadline_fails_fast(monkeypatch, store):
    monkeypatch.setattr(worker_module.job_store, "claim", lambda: make_job(
        deadline_seconds=-1, attempt=worker_module.job_store.MAX_ATTEMPTS))

    async def fake_generation(payload, on_stage, owner_user_id):  # 不应被调用
        raise AssertionError("超时任务不应进入生成流程")

    monkeypatch.setattr(worker_module, "run_generation", fake_generation)
    asyncio.run(Worker().run_once())
    assert store["failed"] == ("job-1", "MODEL_TIMEOUT")


def test_no_job_returns_false(monkeypatch):
    monkeypatch.setattr(worker_module.job_store, "claim", lambda: None)
    assert asyncio.run(Worker().run_once()) is False


def test_running_job_is_stopped_at_deadline(monkeypatch, store):
    monkeypatch.setattr(worker_module.job_store, "claim", lambda: make_job(
        deadline_seconds=0.1, attempt=worker_module.job_store.MAX_ATTEMPTS))

    async def slow_generation(payload, on_stage, owner_user_id, *, job_id, attempt):
        await asyncio.sleep(10)
        pytest.fail("runner returned after the deadline")

    monkeypatch.setattr(worker_module, "run_generation", slow_generation)
    assert asyncio.run(Worker().run_once()) is True
    assert store["failed"] == ("job-1", "MODEL_TIMEOUT")


@pytest.mark.parametrize("job_type,runner", [("generate", "run_generation"), ("edit", "run_edit")])
@pytest.mark.parametrize("code", ["MODEL_TIMEOUT", "DEPENDENCY_UNAVAILABLE", "MODEL_REQUEST_FAILED", "RATE_LIMITED"])
def test_transient_error_requeues_same_job(monkeypatch, store, job_type, runner, code):
    monkeypatch.setattr(worker_module.job_store, "claim", lambda: make_job(job_type=job_type))

    async def fail(*args, **kwargs):
        raise ServiceError(code, "transient error")

    monkeypatch.setattr(worker_module, runner, fail)
    assert asyncio.run(Worker().run_once()) is True
    assert store["requeued"] == ["job-1"]
    assert store["failed"] is None
    assert store["events"] == [("job_retry", {"job_id": "job-1", "type": job_type,
                                               "attempt": 1, "next_attempt": 2, "code": code})]


@pytest.mark.parametrize("code", ["INVALID_PLAN", "INVALID_MODEL_OUTPUT", "VALIDATION_ERROR",
                                  "REPLAN_REQUIRED", "INSUFFICIENT_POIS", "WORKER_INTERRUPTED"])
def test_permanent_error_never_retries(monkeypatch, store, code):
    async def fail(*args, **kwargs):
        raise ServiceError(code, "permanent error")

    monkeypatch.setattr(worker_module, "run_generation", fail)
    assert asyncio.run(Worker().run_once()) is True
    assert store["requeued"] == []
    assert store["failed"] == ("job-1", code)


@pytest.mark.parametrize("job_type,runner,attempt", [
    ("generate", "run_generation", worker_module.job_store.MAX_ATTEMPTS),
    ("edit", "run_edit", worker_module.job_store.MAX_ATTEMPTS),
    ("export", "run_export", 1),
])
def test_transient_error_without_retry_eligibility(monkeypatch, store, job_type, runner, attempt):
    monkeypatch.setattr(worker_module.job_store, "claim", lambda: make_job(job_type=job_type, attempt=attempt))

    async def fail(*args, **kwargs):
        raise ServiceError("MODEL_REQUEST_FAILED", "transient error")

    monkeypatch.setattr(worker_module, runner, fail)
    assert asyncio.run(Worker().run_once()) is True
    assert store["requeued"] == []
    assert store["failed"] == ("job-1", "MODEL_REQUEST_FAILED")
    assert not any(event == "job_retry" for event, _ in store["events"])


def test_requeue_rejected_falls_through_to_failure(monkeypatch, store):
    store["requeue_success"] = False

    async def fail(*args, **kwargs):
        raise ServiceError("MODEL_TIMEOUT", "transient error")

    monkeypatch.setattr(worker_module, "run_generation", fail)
    assert asyncio.run(Worker().run_once()) is True
    assert store["requeued"] == ["job-1"]
    assert store["failed"] == ("job-1", "MODEL_TIMEOUT")
    assert not any(event == "job_retry" for event, _ in store["events"])


def test_worker_reconnects_and_resets_backoff(monkeypatch, store):
    from unittest.mock import AsyncMock
    import psycopg

    worker = Worker()
    run = AsyncMock(side_effect=[psycopg.OperationalError(), psycopg.InterfaceError(), True,
                                 psycopg.OperationalError(), asyncio.CancelledError()])
    sleep = AsyncMock()
    monkeypatch.setattr(worker, "run_once", run)
    monkeypatch.setattr(worker, "_maintain", AsyncMock())
    monkeypatch.setattr(asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker.run_forever())
    assert [call.args[0] for call in sleep.await_args_list] == [1, 2, 1]
    assert run.await_count == 5


def test_second_attempt_reaches_runner(monkeypatch, store):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(worker_module.job_store, "claim", lambda: make_job(attempt=2))
    runner = AsyncMock(return_value={})
    monkeypatch.setattr(worker_module, "run_generation", runner)
    asyncio.run(Worker().run_once())
    assert runner.await_args.kwargs["attempt"] == 2
