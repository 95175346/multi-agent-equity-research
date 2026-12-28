from unittest.mock import patch
from uuid import uuid4

import fakeredis.aioredis
import mongomock
import pytest

from backend.app.services.queue import LEASES_KEY, ResearchTaskQueue
from backend.app.services.task_executor import (
    ResearchTaskExecutionError,
    create_task_document,
)
from backend.app.schemas import ResearchTaskRequest
from research_engine.persistence.reports import ARCHIVES
from research_engine.persistence.research_tasks import RESEARCH_COLLECTION
from worker.app import worker as worker_module
from worker.app.worker import ResearchWorker


pytestmark = pytest.mark.asyncio


async def make_worker(*, max_attempts=3, worker_id="worker-1"):
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    queue = ResearchTaskQueue(redis, visibility_timeout=30, max_attempts=max_attempts)
    db = mongomock.MongoClient(tz_aware=True).multi_agent_research
    worker = ResearchWorker(
        database=db,
        queue=queue,
        worker_id=worker_id,
        poll_interval=0.01,
        cleanup_interval=60,
    )
    return redis, queue, db, worker


def insert_task(db, *, status="queued", payload=None):
    task_id = str(uuid4())
    payload = payload or ResearchTaskRequest(
        symbol="600519", analysis_date="2026-12-24", model="qwen-flash"
    )
    document = create_task_document(task_id, "local", payload)
    document["status"] = status
    db[RESEARCH_COLLECTION].insert_one(document)
    return task_id, payload


def completed_runner(calls):
    def run(database, task_id, payload, *, worker_id=None, attempt=None):
        calls.append((task_id, worker_id, attempt))
        database[RESEARCH_COLLECTION].update_one(
            {"_id": task_id},
            {"$set": {
                "status": "completed",
                "reports": {"market_report": "市场报告", "fundamentals_report": "基本面报告"},
                "branch_results": {
                    "market_analyst": {"status": "completed"},
                    "fundamentals_analyst": {"status": "completed"},
                },
                "node_status": {
                    "market_analyst": "completed",
                    "fundamentals_analyst": "completed",
                    "end": "completed",
                },
            }},
        )
        return database[RESEARCH_COLLECTION].find_one({"_id": task_id})
    return run


async def test_worker_executes_claims_archives_and_acknowledges():
    redis, queue, db, worker = await make_worker()
    task_id, payload = insert_task(db)
    await queue.enqueue(task_id, payload.model_dump(mode="json"))
    calls = []

    with patch.object(worker_module, "execute_research_task", side_effect=completed_runner(calls)):
        assert await worker.run_once() is True

    assert calls == [(task_id, "worker-1", 1)]
    assert (await queue.get_task(task_id))["status"] == "completed"
    assert db[RESEARCH_COLLECTION].find_one({"_id": task_id})["status"] == "completed"
    assert db[ARCHIVES].count_documents({"_id": task_id}) == 1
    assert await worker.run_once() is False


async def test_completed_task_is_not_executed_again():
    redis, queue, db, worker = await make_worker()
    task_id, payload = insert_task(db)
    db[RESEARCH_COLLECTION].update_one(
        {"_id": task_id},
        {"$set": {
            "status": "completed",
            "reports": {"market_report": "已完成"},
            "branch_results": {"market_analyst": {"status": "completed"}},
            "node_status": {"market_analyst": "completed"},
        }},
    )
    await queue.enqueue(task_id, payload.model_dump(mode="json"))

    with patch.object(worker_module, "execute_research_task", side_effect=AssertionError("must not rerun")):
        assert await worker.run_once() is True

    assert (await queue.get_task(task_id))["status"] == "completed"
    assert db[ARCHIVES].count_documents({"_id": task_id}) == 1
    assert db[ARCHIVES].find_one({"_id": task_id})["reports"]["market_report"] == "已完成"


async def test_retryable_failure_requeues_then_marks_failed_after_max_attempts():
    redis, queue, db, worker = await make_worker(max_attempts=2)
    task_id, payload = insert_task(db)
    await queue.enqueue(task_id, payload.model_dump(mode="json"))
    failure = ResearchTaskExecutionError("模型暂时不可用", retryable=True, error_code="model_api")

    with patch.object(worker_module, "execute_research_task", side_effect=failure):
        assert await worker.run_once() is True
        first = await queue.get_task(task_id)
        assert first["status"] == "queued"
        assert first["attempts"] == "1"
        assert db[RESEARCH_COLLECTION].find_one({"_id": task_id})["status"] == "queued"

        assert await worker.run_once() is True
        second = await queue.get_task(task_id)
        assert second["status"] == "failed"
        assert second["attempts"] == "2"
        assert db[RESEARCH_COLLECTION].find_one({"_id": task_id})["status"] == "failed"
        assert db[ARCHIVES].count_documents({"_id": task_id}) == 1


async def test_worker_restart_reclaims_expired_task_and_old_worker_is_stale():
    redis, queue, db, _ = await make_worker(worker_id="worker-old")
    task_id, payload = insert_task(db, status="running")
    await queue.enqueue(task_id, payload.model_dump(mode="json"))
    first = await queue.claim("worker-old")
    assert first["attempts"] == 1
    await redis.zadd(LEASES_KEY, {task_id: 0})

    new_worker = ResearchWorker(
        database=db,
        queue=queue,
        worker_id="worker-new",
        poll_interval=0.01,
    )
    calls = []
    with patch.object(worker_module, "execute_research_task", side_effect=completed_runner(calls)):
        assert await new_worker.run_once() is True

    assert calls == [(task_id, "worker-new", 2)]
    assert (await queue.get_task(task_id))["status"] == "completed"
    assert await queue.ack(task_id, success=True, worker_id="worker-old") is False


async def test_exhausted_visibility_timeout_marks_mongodb_failed_and_archives():
    redis, queue, db, worker = await make_worker(max_attempts=1, worker_id="worker-restarted")
    task_id, payload = insert_task(db, status="running")
    await queue.enqueue(task_id, payload.model_dump(mode="json"))
    await queue.claim("dead-worker")
    await redis.zadd(LEASES_KEY, {task_id: 0})

    assert await worker.run_once() is False
    assert (await queue.get_task(task_id))["status"] == "failed"
    assert db[RESEARCH_COLLECTION].find_one({"_id": task_id})["status"] == "failed"
    assert db[ARCHIVES].count_documents({"_id": task_id}) == 1


async def test_invalid_payload_is_failed_without_running_engine():
    redis, queue, db, worker = await make_worker()
    task_id, _ = insert_task(db)
    await queue.enqueue(task_id, {"symbol": "invalid"})

    with patch.object(worker_module, "execute_research_task", side_effect=AssertionError("must not run")):
        assert await worker.run_once() is True

    record = db[RESEARCH_COLLECTION].find_one({"_id": task_id})
    assert record["status"] == "failed"
    assert record["error"].startswith("invalid_payload:")
    assert (await queue.get_task(task_id))["status"] == "failed"
