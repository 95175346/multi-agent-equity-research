from unittest.mock import patch

import fakeredis.aioredis
from fastapi.testclient import TestClient
import mongomock

from backend.app.api import research as api
from backend.app.main import create_app
from backend.app.services.queue import ResearchTaskQueue
from backend.app.services import task_executor
from backend.app.core.config import Settings
from research_engine.persistence.research_tasks import RESEARCH_COLLECTION
from worker.app.worker import ResearchWorker


def test_submit_queue_worker_status_archive_and_download_end_to_end():
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    queue = ResearchTaskQueue(redis, visibility_timeout=30, max_attempts=3)
    database = mongomock.MongoClient(tz_aware=True).multi_agent_research
    application = create_app()
    application.state.task_queue = queue
    application.dependency_overrides[api.get_current_user_id] = lambda: "local"
    application.dependency_overrides[api.get_mongo_db_sync] = lambda: database
    client = TestClient(application)
    try:
        meta = client.get("/api/research/meta")
        assert meta.status_code == 200
        assert meta.json()["data"]["app_name"] == "多智能体投研协作平台"

        demo_settings = Settings(
            RESEARCH_DEMO_MODE=True,
            MARKET_ANALYST_LOOKBACK_DAYS=60,
        )
        with patch.object(task_executor, "get_settings", return_value=demo_settings):
            submitted = client.post("/api/research/tasks", json={
                "symbol": "600519",
                "analysis_date": "2026-11-29",
                "model": "qwen-flash",
                "enabled_analysts": ["market_analyst", "fundamentals_analyst"],
                "research_depth": "标准",
                "with_researchers": True,
                "with_manager": True,
                "with_risk": True,
                "with_final_brief": True,
                "with_reflection": False,
            })
            assert submitted.status_code == 202, submitted.text
            task_id = submitted.json()["data"]["task_id"]
            queued = client.get(f"/api/research/tasks/{task_id}").json()["data"]
            assert queued["status"] == "queued"

            worker = ResearchWorker(
                database=database,
                queue=queue,
                worker_id="integration-worker",
                poll_interval=0.01,
            )
            # The worker executes synchronously in its event loop.
            import asyncio
            assert asyncio.run(worker.run_once()) is True

        completed = client.get(f"/api/research/tasks/{task_id}").json()["data"]
        assert completed["status"] == "completed"
        assert completed["node_status"]["final_brief"] == "completed"
        assert completed["trader_investment_plan"]
        assert database[RESEARCH_COLLECTION].find_one({"_id": task_id})["status"] == "completed"

        archives = client.get("/api/research/reports").json()["data"]
        assert archives["total"] == 1
        assert archives["items"][0]["task_id"] == task_id

        detail = client.get(f"/api/research/reports/{task_id}").json()["data"]
        assert detail["reports"]["market_report"]
        assert detail["reports"]["fundamentals_report"]
        assert detail["trader_investment_plan"]

        final_download = client.get(f"/api/research/tasks/{task_id}/reports/final_brief/download")
        assert final_download.status_code == 200
        assert final_download.text == completed["trader_investment_plan"]
        archive_download = client.get(f"/api/research/reports/{task_id}?download=true")
        assert archive_download.status_code == 200
        assert "最终简报" in archive_download.text or "研究整合员简报" in archive_download.text
    finally:
        client.close()
