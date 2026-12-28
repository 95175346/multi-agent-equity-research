"""Redis worker executing queued research tasks."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import os
import socket
import time
from typing import Any

from pymongo.database import Database
from pymongo.errors import PyMongoError

from backend.app.core.config import get_settings
from backend.app.schemas import ResearchTaskRequest
from backend.app.services.queue import ResearchTaskQueue
from backend.app.services.task_executor import (
    ResearchTaskExecutionError,
    execute_research_task,
)
from research_engine.persistence.reports import ARCHIVES, archive
from research_engine.persistence.research_tasks import RESEARCH_COLLECTION

logger = logging.getLogger(__name__)


class ResearchWorker:
    def __init__(
        self,
        *,
        database: Database,
        queue: ResearchTaskQueue,
        worker_id: str | None = None,
        poll_interval: float | None = None,
        cleanup_interval: float | None = None,
        visibility_timeout: int | None = None,
    ) -> None:
        settings = get_settings()
        self.database = database
        self.queue = queue
        self.worker_id = worker_id or f"research-worker-{socket.gethostname()}-{os.getpid()}"
        self.poll_interval = poll_interval if poll_interval is not None else settings.QUEUE_POLL_INTERVAL_SECONDS
        self.cleanup_interval = cleanup_interval if cleanup_interval is not None else settings.QUEUE_CLEANUP_INTERVAL_SECONDS
        self.visibility_timeout = visibility_timeout if visibility_timeout is not None else settings.QUEUE_VISIBILITY_TIMEOUT_SECONDS
        self._stop = asyncio.Event()
        self._last_cleanup = 0.0

    def stop(self) -> None:
        self._stop.set()

    def _collection(self):
        return self.database[RESEARCH_COLLECTION]

    def _mark_failed(self, task_id: str, error: str) -> None:
        """Set a non-terminal MongoDB task to failed without clobbering completed work."""
        now = datetime.now(timezone.utc)
        try:
            self._collection().update_one(
                {"_id": task_id, "status": {"$in": ["queued", "pending", "running"]}},
                {"$set": {
                    "status": "failed",
                    "error": error,
                    "last_error": error,
                    "updated_at": now,
                }},
            )
        except PyMongoError:
            logger.exception("Unable to mark research task failed in MongoDB task_id=%s", task_id)

    def _mark_retry_queued(self, task_id: str, error: str) -> None:
        try:
            self._collection().update_one(
                {"_id": task_id, "status": {"$in": ["queued", "pending", "running"]}},
                {"$set": {
                    "status": "queued",
                    "last_error": error[:500],
                    "updated_at": datetime.now(timezone.utc),
                }},
            )
        except PyMongoError:
            logger.exception("Unable to mark research task for retry task_id=%s", task_id)

    def _archive_terminal(self, task: dict[str, Any] | None) -> None:
        if not task or task.get("status") not in {"completed", "partial", "failed"}:
            return
        try:
            archive(self.database, task)
        except PyMongoError:
            logger.exception("Unable to archive completed research task task_id=%s", task.get("task_id"))

    async def _sync_failed_tasks(self) -> None:
        for task_id in await self.queue.failed_task_ids():
            existing_archive = self.database[ARCHIVES].find_one({"_id": task_id}, {"_id": 1})
            if existing_archive:
                continue
            record = await self.queue.get_task(task_id) or {}
            error = str(record.get("last_error") or "任务队列重试次数已耗尽")
            self._mark_failed(task_id, error)
            self._archive_terminal(self._collection().find_one({"_id": task_id}))

    async def _sweep_expired(self) -> dict[str, int]:
        result = await self.queue.requeue_expired()
        if result.get("requeued"):
            logger.info("requeued expired tasks count=%s", result["requeued"])
        if result.get("failed"):
            logger.warning("expired tasks exhausted retries count=%s", result["failed"])
        await self._sync_failed_tasks()
        return result

    async def run_once(self, *, force_sweep: bool = True) -> bool:
        if force_sweep:
            await self._sweep_expired()
        else:
            await self._sync_failed_tasks()
        claimed = await self.queue.claim(self.worker_id)
        if not claimed:
            return False
        await self._process_claimed(claimed)
        return True

    async def _retry_or_fail(self, task_id: str, attempts: int, error: str) -> None:
        if attempts < self.queue.max_attempts:
            self._mark_retry_queued(task_id, error)
            outcome = await self.queue.nack(
                task_id,
                worker_id=self.worker_id,
                error=error,
            )
            if outcome == "failed":
                self._mark_failed(task_id, error)
                self._archive_terminal(self._collection().find_one({"_id": task_id}))
            elif outcome == "stale":
                logger.warning("retry acknowledgement rejected as stale task_id=%s", task_id)
            return
        self._mark_failed(task_id, error)
        self._archive_terminal(self._collection().find_one({"_id": task_id}))
        await self.queue.ack(task_id, success=False, error=error, worker_id=self.worker_id)

    async def _process_claimed(self, claimed: dict[str, Any]) -> None:
        task_id = str(claimed["task_id"])
        attempts = int(claimed.get("attempts") or 1)
        try:
            task = self._collection().find_one({"_id": task_id})
        except PyMongoError as exc:
            logger.exception("MongoDB unavailable while reading claimed task task_id=%s", task_id)
            await self._retry_or_fail(task_id, attempts, f"database_unavailable:{type(exc).__name__}")
            return
        if not task:
            await self.queue.ack(
                task_id,
                success=False,
                error="task_missing",
                worker_id=self.worker_id,
            )
            return
        if task.get("status") in {"completed", "partial"}:
            self._archive_terminal(task)
            await self.queue.ack(task_id, success=True, worker_id=self.worker_id)
            logger.info("skipped already completed task task_id=%s status=%s", task_id, task.get("status"))
            return
        if task.get("status") == "failed":
            await self.queue.ack(
                task_id,
                success=False,
                error=str(task.get("error") or "task_already_failed"),
                worker_id=self.worker_id,
            )
            return

        try:
            payload = ResearchTaskRequest.model_validate(claimed.get("payload") or {})
        except Exception as exc:
            logger.warning("invalid queued task payload task_id=%s error=%s", task_id, type(exc).__name__)
            error = f"invalid_payload:{type(exc).__name__}"
            self._mark_failed(task_id, error)
            await self.queue.ack(task_id, success=False, error=error, worker_id=self.worker_id)
            return

        heartbeat = asyncio.create_task(self._heartbeat_loop(task_id))
        try:
            final = await asyncio.to_thread(
                execute_research_task,
                self.database,
                task_id,
                payload,
                worker_id=self.worker_id,
                attempt=attempts,
            )
            status = str((final or {}).get("status") or "failed")
            if status in {"completed", "partial"}:
                self._archive_terminal(final)
                await self.queue.ack(task_id, success=True, worker_id=self.worker_id)
                logger.info("research task finished task_id=%s status=%s", task_id, status)
            elif status == "running":
                logger.warning("execution lease lost task_id=%s", task_id)
            else:
                error = str((final or {}).get("error") or "execution_failed")
                self._mark_failed(task_id, error)
                await self.queue.ack(task_id, success=False, error=error, worker_id=self.worker_id)
        except ResearchTaskExecutionError as exc:
            logger.warning(
                "research task failed task_id=%s retryable=%s code=%s error=%s",
                task_id,
                exc.retryable,
                exc.error_code,
                exc,
            )
            if exc.retryable:
                await self._retry_or_fail(task_id, attempts, str(exc))
            else:
                self._mark_failed(task_id, str(exc))
                await self.queue.ack(task_id, success=False, error=str(exc), worker_id=self.worker_id)
        except Exception as exc:
            logger.exception("unexpected worker error task_id=%s", task_id)
            await self._retry_or_fail(task_id, attempts, f"worker_error:{type(exc).__name__}")
        finally:
            heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass

    async def _heartbeat_loop(self, task_id: str) -> None:
        interval = max(1.0, self.visibility_timeout / 3)
        while not self._stop.is_set():
            await asyncio.sleep(interval)
            try:
                if not await self.queue.heartbeat(task_id, self.worker_id):
                    return
            except Exception:
                logger.warning("heartbeat failed task_id=%s", task_id)

    async def run_forever(self) -> None:
        logger.info("research worker started worker_id=%s", self.worker_id)
        while not self._stop.is_set():
            now = time.monotonic()
            force_sweep = now - self._last_cleanup >= self.cleanup_interval
            try:
                processed = await self.run_once(force_sweep=force_sweep)
            except Exception:
                logger.exception("research worker poll failed")
                processed = False
            if force_sweep:
                self._last_cleanup = now
            if not processed:
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval)
                except asyncio.TimeoutError:
                    pass
        logger.info("research worker stopped worker_id=%s", self.worker_id)
