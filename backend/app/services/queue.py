"""Redis-backed queue for the standalone research platform.

The queue owns delivery semantics only: ready ordering, visibility leases,
retries, and acknowledgement. MongoDB remains the source of truth for task
status and reports.
"""

from __future__ import annotations

import json
import time
from typing import Any, Optional

from redis.asyncio import Redis

READY_KEY = "research:queue:ready"
LEASES_KEY = "research:queue:leases"
PROCESSING_KEY = "research:queue:processing"
COMPLETED_KEY = "research:queue:completed"
FAILED_KEY = "research:queue:failed"
TASK_KEY_PREFIX = "research:queue:task:"


_ENQUEUE_SCRIPT = """
local status = redis.call('HGET', KEYS[1], 'status')
if status then
  return 0
end
redis.call('HSET', KEYS[1],
  'task_id', ARGV[1],
  'status', 'queued',
  'payload', ARGV[2],
  'attempts', '0',
  'enqueued_at', ARGV[3])
redis.call('ZADD', KEYS[2], tonumber(ARGV[3]), ARGV[1])
return 1
"""

_CLAIM_SCRIPT = """
while true do
  local popped = redis.call('ZPOPMIN', KEYS[1], 1)
  if #popped == 0 then
    return nil
  end
  local task_id = popped[1]
  local task_key = ARGV[1] .. task_id
  local status = redis.call('HGET', task_key, 'status')
  if status ~= 'completed' and status ~= 'failed' and status ~= 'processing' then
    local attempts = redis.call('HINCRBY', task_key, 'attempts', 1)
    if attempts > tonumber(ARGV[5]) then
      redis.call('HSET', task_key,
        'status', 'failed',
        'last_error', 'max_attempts_exceeded',
        'finished_at', ARGV[3])
      redis.call('SREM', KEYS[3], task_id)
      redis.call('ZREM', KEYS[2], task_id)
      redis.call('SADD', KEYS[4], task_id)
    else
      redis.call('HSET', task_key,
        'status', 'processing',
        'worker_id', ARGV[2],
        'started_at', ARGV[3])
      redis.call('ZADD', KEYS[2], tonumber(ARGV[3]) + tonumber(ARGV[4]), task_id)
      redis.call('SADD', KEYS[3], task_id)
      return task_id
    end
  end
end
"""

_HEARTBEAT_SCRIPT = """
if redis.call('HGET', KEYS[1], 'worker_id') ~= ARGV[1] then
  return 0
end
if redis.call('HGET', KEYS[1], 'status') ~= 'processing' then
  return 0
end
local task_id = redis.call('HGET', KEYS[1], 'task_id')
redis.call('ZADD', KEYS[2], tonumber(ARGV[2]) + tonumber(ARGV[3]), task_id)
return 1
"""

_ACK_SCRIPT = """
local worker_id = redis.call('HGET', KEYS[1], 'worker_id')
if ARGV[1] ~= '' and worker_id ~= ARGV[1] then
  return 0
end
local current = redis.call('HGET', KEYS[1], 'status')
if current == 'completed' or current == 'failed' then
  return 1
end
local target = 'failed'
local target_set = KEYS[5]
local ready_key = KEYS[6]
if ARGV[2] == '1' then
  target = 'completed'
  target_set = KEYS[4]
end
redis.call('HSET', KEYS[1], 'status', target, 'finished_at', ARGV[3])
if ARGV[4] ~= '' then
  redis.call('HSET', KEYS[1], 'last_error', ARGV[4])
end
redis.call('ZREM', KEYS[2], redis.call('HGET', KEYS[1], 'task_id'))
redis.call('ZREM', ready_key, redis.call('HGET', KEYS[1], 'task_id'))
redis.call('SREM', KEYS[3], redis.call('HGET', KEYS[1], 'task_id'))
redis.call('SADD', target_set, redis.call('HGET', KEYS[1], 'task_id'))
return 1
"""

_NACK_SCRIPT = """
local task_id = redis.call('HGET', KEYS[1], 'task_id')
if redis.call('HGET', KEYS[1], 'worker_id') ~= ARGV[1] then
  return -1
end
if redis.call('HGET', KEYS[1], 'status') ~= 'processing' then
  return -2
end
local attempts = tonumber(redis.call('HGET', KEYS[1], 'attempts') or '0')
redis.call('ZREM', KEYS[2], task_id)
redis.call('SREM', KEYS[3], task_id)
redis.call('HSET', KEYS[1], 'last_error', ARGV[5])
if attempts >= tonumber(ARGV[4]) then
  redis.call('HSET', KEYS[1], 'status', 'failed', 'finished_at', ARGV[2])
  redis.call('SADD', KEYS[5], task_id)
  return 0
end
local retry_at = tonumber(ARGV[2]) + tonumber(ARGV[3])
redis.call('HSET', KEYS[1], 'status', 'queued', 'retry_at', tostring(retry_at))
redis.call('ZADD', KEYS[4], retry_at, task_id)
return 1
"""

_REQUEUE_SCRIPT = """
local ids = redis.call('ZRANGEBYSCORE', KEYS[2], '-inf', ARGV[2], 'LIMIT', 0, 100)
local requeued = 0
local failed = 0
for _, task_id in ipairs(ids) do
  local task_key = ARGV[1] .. task_id
  local status = redis.call('HGET', task_key, 'status')
  if status == 'processing' then
    local attempts = tonumber(redis.call('HGET', task_key, 'attempts') or '0')
    if attempts >= tonumber(ARGV[4]) then
      redis.call('HSET', task_key,
        'status', 'failed',
        'last_error', 'visibility_timeout',
        'finished_at', ARGV[2])
      redis.call('SADD', KEYS[4], task_id)
      failed = failed + 1
    else
      redis.call('HSET', task_key,
        'status', 'queued',
        'last_error', 'visibility_timeout',
        'requeued_at', ARGV[2])
      redis.call('ZADD', KEYS[1], tonumber(ARGV[2]), task_id)
      requeued = requeued + 1
    end
  end
  redis.call('ZREM', KEYS[2], task_id)
  redis.call('SREM', KEYS[3], task_id)
end
return {requeued, failed}
"""


class ResearchTaskQueue:
    """Atomic Redis queue with visibility leases and bounded retries."""

    def __init__(self, redis: Redis, *, visibility_timeout: int = 300, max_attempts: int = 3):
        self.redis = redis
        self.visibility_timeout = max(1, int(visibility_timeout))
        self.max_attempts = max(1, int(max_attempts))

    @staticmethod
    def _task_key(task_id: str) -> str:
        return TASK_KEY_PREFIX + task_id

    async def enqueue(self, task_id: str, payload: dict[str, Any]) -> bool:
        """Idempotently add a task; terminal or existing records are left intact."""
        now = str(time.time())
        value = await self.redis.eval(
            _ENQUEUE_SCRIPT,
            2,
            self._task_key(task_id),
            READY_KEY,
            task_id,
            json.dumps(payload, ensure_ascii=False),
            now,
        )
        return bool(int(value or 0))

    async def claim(self, worker_id: str) -> Optional[dict[str, Any]]:
        now = time.time()
        task_id = await self.redis.eval(
            _CLAIM_SCRIPT,
            4,
            READY_KEY,
            LEASES_KEY,
            PROCESSING_KEY,
            FAILED_KEY,
            TASK_KEY_PREFIX,
            worker_id,
            str(now),
            str(self.visibility_timeout),
            str(self.max_attempts),
        )
        if not task_id:
            return None
        record = await self.get_task(str(task_id))
        if not record:
            return None
        try:
            payload = json.loads(record.get("payload") or "{}")
        except ValueError:
            payload = {}
        return {
            **record,
            "task_id": str(task_id),
            "payload": payload,
            "attempts": int(record.get("attempts") or 0),
        }

    async def heartbeat(self, task_id: str, worker_id: str) -> bool:
        value = await self.redis.eval(
            _HEARTBEAT_SCRIPT,
            2,
            self._task_key(task_id),
            LEASES_KEY,
            worker_id,
            str(time.time()),
            str(self.visibility_timeout),
        )
        return bool(int(value or 0))

    async def ack(
        self,
        task_id: str,
        *,
        success: bool,
        error: str | None = None,
        worker_id: str | None = None,
    ) -> bool:
        value = await self.redis.eval(
            _ACK_SCRIPT,
            6,
            self._task_key(task_id),
            LEASES_KEY,
            PROCESSING_KEY,
            COMPLETED_KEY,
            FAILED_KEY,
            READY_KEY,
            worker_id or "",
            "1" if success else "0",
            str(time.time()),
            (error or "")[:500],
        )
        return bool(int(value or 0))

    async def nack(
        self,
        task_id: str,
        *,
        worker_id: str,
        error: str,
        delay_seconds: float = 0.0,
    ) -> str:
        """Return ``requeued``, ``failed``, ``missing`` or ``stale``."""
        value = await self.redis.eval(
            _NACK_SCRIPT,
            5,
            self._task_key(task_id),
            LEASES_KEY,
            PROCESSING_KEY,
            READY_KEY,
            FAILED_KEY,
            worker_id,
            str(time.time()),
            str(max(0.0, float(delay_seconds))),
            str(self.max_attempts),
            error[:500],
        )
        code = int(value)
        if code == 1:
            return "requeued"
        if code == 0:
            return "failed"
        if code == -1:
            return "stale"
        return "missing"

    async def requeue_expired(self) -> dict[str, int]:
        now = str(time.time())
        result = await self.redis.eval(
            _REQUEUE_SCRIPT,
            4,
            READY_KEY,
            LEASES_KEY,
            PROCESSING_KEY,
            FAILED_KEY,
            TASK_KEY_PREFIX,
            now,
            str(self.visibility_timeout),
            str(self.max_attempts),
        )
        requeued, failed = (list(result) + [0, 0])[:2]
        return {"requeued": int(requeued or 0), "failed": int(failed or 0)}

    async def get_task(self, task_id: str) -> Optional[dict[str, Any]]:
        value = await self.redis.hgetall(self._task_key(task_id))
        return dict(value) if value else None

    async def failed_task_ids(self) -> list[str]:
        values = await self.redis.smembers(FAILED_KEY)
        return sorted(str(value) for value in values)

    async def queue_sizes(self) -> dict[str, int]:
        ready = int(await self.redis.zcard(READY_KEY))
        processing = int(await self.redis.scard(PROCESSING_KEY))
        completed = int(await self.redis.scard(COMPLETED_KEY))
        failed = int(await self.redis.scard(FAILED_KEY))
        return {"ready": ready, "processing": processing, "completed": completed, "failed": failed}

    async def close(self) -> None:
        """The Redis client is owned by the application lifecycle."""
        return None
