import pytest
import fakeredis.aioredis

from backend.app.services.queue import (
    FAILED_KEY,
    LEASES_KEY,
    READY_KEY,
    ResearchTaskQueue,
)


pytestmark = pytest.mark.asyncio


async def make_queue(*, visibility_timeout=30, max_attempts=3):
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    return redis, ResearchTaskQueue(
        redis,
        visibility_timeout=visibility_timeout,
        max_attempts=max_attempts,
    )


async def test_queue_uses_research_namespace_and_preserves_payload():
    redis, queue = await make_queue()
    payload = {"symbol": "600519", "analysis_date": "2026-12-24", "model": "qwen-flash"}
    assert await queue.enqueue("task-1", payload) is True
    assert await queue.enqueue("task-1", payload) is False

    claimed = await queue.claim("worker-1")
    assert claimed["task_id"] == "task-1"
    assert claimed["payload"] == payload
    assert claimed["attempts"] == 1

    keys = await redis.keys("*")
    assert keys
    assert all(key.startswith("research:") for key in keys)


async def test_heartbeat_and_ack_respect_worker_ownership():
    redis, queue = await make_queue()
    await queue.enqueue("task-1", {"symbol": "600519"})
    await queue.claim("worker-1")

    assert await queue.heartbeat("task-1", "worker-1") is True
    assert await queue.heartbeat("task-1", "worker-2") is False
    assert await queue.ack("task-1", success=True, worker_id="worker-2") is False
    assert await queue.ack("task-1", success=True, worker_id="worker-1") is True
    record = await queue.get_task("task-1")
    assert record["status"] == "completed"
    assert await redis.zscore(LEASES_KEY, "task-1") is None


async def test_expired_lease_is_requeued_and_stale_worker_cannot_ack():
    redis, queue = await make_queue(visibility_timeout=300, max_attempts=3)
    await queue.enqueue("task-1", {"symbol": "600519"})
    first = await queue.claim("worker-1")
    assert first["attempts"] == 1
    await redis.zadd(LEASES_KEY, {"task-1": 0})

    sweep = await queue.requeue_expired()
    assert sweep == {"requeued": 1, "failed": 0}
    second = await queue.claim("worker-2")
    assert second["task_id"] == "task-1"
    assert second["attempts"] == 2
    assert await queue.ack("task-1", success=True, worker_id="worker-1") is False
    assert await queue.ack("task-1", success=True, worker_id="worker-2") is True


async def test_nack_requeues_then_exhausts_attempts():
    redis, queue = await make_queue(max_attempts=2)
    await queue.enqueue("task-1", {"symbol": "600519"})
    first = await queue.claim("worker-1")
    assert first["attempts"] == 1
    assert await queue.nack("task-1", worker_id="worker-1", error="temporary") == "requeued"
    second = await queue.claim("worker-2")
    assert second["attempts"] == 2
    assert await queue.nack("task-1", worker_id="worker-2", error="still failing") == "failed"
    record = await queue.get_task("task-1")
    assert record["status"] == "failed"
    assert record["last_error"] == "still failing"
    assert "task-1" in await queue.failed_task_ids()
    assert await redis.scard(FAILED_KEY) == 1


async def test_visibility_timeout_exhaustion_marks_failed():
    redis, queue = await make_queue(max_attempts=1)
    await queue.enqueue("task-1", {"symbol": "600519"})
    await queue.claim("worker-1")
    await redis.zadd(LEASES_KEY, {"task-1": 0})
    sweep = await queue.requeue_expired()
    assert sweep == {"requeued": 0, "failed": 1}
    record = await queue.get_task("task-1")
    assert record["status"] == "failed"
    assert record["last_error"] == "visibility_timeout"
    assert await queue.claim("worker-2") is None
    assert await redis.zcard(READY_KEY) == 0
