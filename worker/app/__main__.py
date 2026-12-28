"""Run the standalone research worker."""

from __future__ import annotations

import asyncio
import logging
import signal

from backend.app.core.config import get_settings, validate_runtime_settings
from backend.app.core.database import close_mongo, close_redis, get_mongo_db_sync, init_redis
from backend.app.services.queue import ResearchTaskQueue
from research_engine.persistence.indexes import ensure_indexes
from research_engine.persistence.mongo_bindings import MongoToolBindings
from worker.app.worker import ResearchWorker


async def _run() -> None:
    settings = get_settings()
    validate_runtime_settings(settings)
    database = get_mongo_db_sync()
    ensure_indexes(database)
    MongoToolBindings(database).seed_market_analyst()
    redis = await init_redis()
    queue = ResearchTaskQueue(
        redis,
        visibility_timeout=settings.QUEUE_VISIBILITY_TIMEOUT_SECONDS,
        max_attempts=settings.QUEUE_MAX_ATTEMPTS,
    )
    worker = ResearchWorker(database=database, queue=queue)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.stop)
        except NotImplementedError:
            pass
    try:
        await worker.run_forever()
    finally:
        await close_redis()
        close_mongo()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(_run())


if __name__ == "__main__":
    main()
