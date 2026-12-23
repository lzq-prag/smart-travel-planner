"""单 Worker：轮询 jobs 表执行生成任务。

运行期间续租，清扫过期租约；中断后由用户重试。
阶段推进前检查任务是否被用户取消，取消即中止，不写入结果。
"""
import asyncio
import time
from contextlib import suppress
from datetime import datetime, timezone

import psycopg

from app import job_store
from app.observability import elapsed_ms, log_event
from app.errors import ServiceError
from app.services.editing import run_edit
from app.services.exporting import run_export
from app.services.generation import run_generation

RETRYABLE_CODES = frozenset({"MODEL_TIMEOUT", "DEPENDENCY_UNAVAILABLE", "MODEL_REQUEST_FAILED", "RATE_LIMITED"})


class _Cancelled(Exception):
    """任务已被用户取消，静默退出。"""


class Worker:
    def __init__(self, poll_seconds: float = 2.0):
        self.poll_seconds = poll_seconds

    def sweep(self) -> int:
        return job_store.sweep_stale()

    async def run_once(self) -> bool:
        job = await asyncio.to_thread(job_store.claim)
        if job is None:
            return False
        job_id = job["job_id"]
        attempt = job["attempt"]
        try:
            await self._execute(job)
        except _Cancelled:
            return True
        except ServiceError as exc:
            if (job["type"] in ("generate", "edit") and exc.code in RETRYABLE_CODES
                    and attempt < job_store.MAX_ATTEMPTS):
                if await asyncio.to_thread(job_store.requeue, job_id, attempt):
                    log_event("job_retry", job_id=job_id, type=job["type"], attempt=attempt,
                              next_attempt=attempt + 1, code=exc.code)
                    return True
            log_event("job_failed", job_id=job_id, code=exc.code, message=str(exc)[:200])
            await asyncio.to_thread(job_store.finish_failure, job_id, exc.code, attempt)
            return True
        except Exception as exc:
            log_event("job_crashed", job_id=job_id, error_type=type(exc).__name__)
            await asyncio.to_thread(job_store.finish_failure, job_id, "INTERNAL_ERROR", attempt)
            return True
        return True

    async def _execute(self, job) -> dict:
        job_id = job["job_id"]
        remaining = (job["deadline_at"] - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            raise ServiceError("MODEL_TIMEOUT", "任务已超过总截止时间")

        started = time.perf_counter()

        def on_stage(stage: str) -> None:
            if job_store.is_cancelled(job_id):
                raise _Cancelled
            if not job_store.update_stage(job_id, stage, job["attempt"]):
                raise ServiceError("WORKER_INTERRUPTED", "Task lease expired")
            log_event("stage", job_id=job_id, type=job.get("type"), stage=stage,
                      elapsed_ms=elapsed_ms(started, time.perf_counter()))

        runners = {"generate": run_generation, "edit": run_edit, "export": run_export}
        runner = runners[job["type"]]
        heartbeat = asyncio.create_task(self._heartbeat(job_id, job["attempt"]))
        try:
            async with asyncio.timeout(remaining):
                result = await runner(job["input"], on_stage, job["owner_user_id"], job_id=job_id,
                                      attempt=job["attempt"])
        except TimeoutError:
            raise ServiceError("MODEL_TIMEOUT", "任务已超过总截止时间") from None
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        log_event("stage", job_id=job_id, type=job["type"], stage="completed",
                  elapsed_ms=elapsed_ms(started, time.perf_counter()))
        return result

    async def _heartbeat(self, job_id: str, attempt: int) -> None:
        while True:
            await asyncio.sleep(job_store.HEARTBEAT_SECONDS)
            try:
                if not await asyncio.to_thread(job_store.heartbeat, job_id, attempt):
                    return
            except Exception as exc:
                log_event("heartbeat_failed", job_id=job_id, error_type=type(exc).__name__)

    async def run_forever(self, *, retention: bool = False) -> None:
        maintenance = asyncio.create_task(self._maintain(retention))
        try:
            delay = 1
            while True:
                try:
                    processed = await self.run_once()
                except (psycopg.OperationalError, psycopg.InterfaceError) as exc:
                    log_event("worker_db_retry", error_type=type(exc).__name__, delay_seconds=delay)
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 30)
                    continue
                delay = 1
                if not processed:
                    await asyncio.sleep(self.poll_seconds)
        finally:
            maintenance.cancel()
            with suppress(asyncio.CancelledError):
                await maintenance

    async def _maintain(self, retention: bool) -> None:
        from app.maintenance import prune_expired

        next_retention = 0.0
        while True:
            try:
                await asyncio.to_thread(self.sweep)
                if retention and time.monotonic() >= next_retention:
                    next_retention = time.monotonic() + 3600
                    await asyncio.to_thread(prune_expired)
            except Exception as exc:
                log_event("maintenance_failed", error_type=type(exc).__name__)
            await asyncio.sleep(job_store.HEARTBEAT_SECONDS)
