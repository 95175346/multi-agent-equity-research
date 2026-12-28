from unittest.mock import AsyncMock, MagicMock, patch
from types import SimpleNamespace

import mongomock

from research_engine.persistence.mongo_bindings import MongoToolBindings
from research_engine.tools.identifiers import MARKET_ANALYST_ID, MARKET_TOOL_ID
from worker.app import __main__ as worker_main


def test_default_market_binding_seed_is_idempotent_and_preserves_disable():
    database = mongomock.MongoClient().multi_agent_research
    bindings = MongoToolBindings(database)

    assert bindings.seed_market_analyst() is True
    assert bindings.seed_market_analyst() is False
    assert bindings.get_tool_ids(MARKET_ANALYST_ID) == [MARKET_TOOL_ID]

    database.research_tool_bindings.update_one(
        {"_id": MARKET_ANALYST_ID}, {"$set": {"enabled": False}}
    )
    assert bindings.seed_market_analyst() is False
    assert bindings.get_tool_ids(MARKET_ANALYST_ID) == []


def test_worker_startup_seeds_default_market_binding():
    import asyncio

    database = mongomock.MongoClient().multi_agent_research
    worker = MagicMock()
    worker.run_forever = AsyncMock()
    settings = SimpleNamespace(
        QUEUE_VISIBILITY_TIMEOUT_SECONDS=300,
        QUEUE_MAX_ATTEMPTS=3,
    )
    with patch.object(worker_main, "get_settings", return_value=settings), \
         patch.object(worker_main, "get_mongo_db_sync", return_value=database), \
         patch.object(worker_main, "init_redis", new=AsyncMock(return_value=object())), \
         patch.object(worker_main, "ResearchTaskQueue", return_value=MagicMock()), \
         patch.object(worker_main, "ResearchWorker", return_value=worker), \
         patch.object(worker_main, "close_redis", new=AsyncMock()), \
         patch.object(worker_main, "close_mongo"):
        asyncio.run(worker_main._run())

    record = database.research_tool_bindings.find_one({"_id": MARKET_ANALYST_ID})
    assert record["enabled"] is True
    assert record["tool_ids"] == [MARKET_TOOL_ID]
    worker.run_forever.assert_awaited_once()
