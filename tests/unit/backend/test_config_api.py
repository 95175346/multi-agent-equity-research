from datetime import datetime, timezone
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
import mongomock
from pymongo.errors import ConnectionFailure, OperationFailure, ServerSelectionTimeoutError
import pytest
from redis import exceptions as redis_exceptions

from backend.app.api import config as config_api
from backend.app.api import research as research_api
from backend.app.core import auth as auth_module
from backend.app import main as main_module
from backend.app.schemas import ResearchTaskRequest
from backend.app.services import config_service
from backend.app.services import task_executor
from backend.app.services.task_executor import (
    ResearchTaskExecutionError,
    create_task_document,
    execute_research_task,
)
from research_engine.persistence.indexes import (
    ARCHIVE_INDEX_NAME,
    ensure_indexes,
    inspect_indexes,
)
from research_engine.persistence.mongo_bindings import MongoToolBindings
from research_engine.persistence.reports import ARCHIVES
from research_engine.persistence.research_tasks import RESEARCH_COLLECTION
from research_engine.settings import Settings

PROJECT_ROOT = __import__("pathlib").Path(__file__).resolve().parents[3]
MODELS_PATH = PROJECT_ROOT / "config" / "models.json"


class StubQueue:
    def __init__(self):
        self.enqueued = []

    async def enqueue(self, task_id, payload):
        self.enqueued.append((task_id, payload))
        return True


def configure_test_settings(monkeypatch, tmp_path, **overrides):
    monkeypatch.setattr("research_engine.model_catalog._dotenv_path", lambda: tmp_path / "missing.env")
    for name in ("DASHSCOPE_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    values = {
        "MODEL_CONFIG_PATH": MODELS_PATH,
        "DASHSCOPE_API_KEY": "test-dashscope-key",
        "DEEPSEEK_API_KEY": "",
    }
    values.update(overrides)
    return Settings(**values)


def test_config_summary_and_models_expose_availability_without_secrets(tmp_path, monkeypatch):
    settings = configure_test_settings(
        monkeypatch,
        tmp_path,
        MONGODB_URI="mongodb://service-user:db-password-secret@mongo.internal:27017/multi_agent_research?authSource=admin&tls=true",
        REDIS_URL="rediss://:redis-password-secret@redis.internal:6380/2",
        DASHSCOPE_API_KEY="dashscope-api-secret",
    )
    application = FastAPI()
    application.include_router(config_api.router, prefix="/api/config")
    application.dependency_overrides[config_api.get_current_user_id] = lambda: "local"
    client = TestClient(application)

    with patch.object(config_api, "get_settings", return_value=settings):
        summary = client.get("/api/config/summary")
        models = client.get("/api/config/models")

    assert summary.status_code == 200
    assert models.status_code == 200
    summary_data = summary.json()["data"]
    models_data = models.json()["data"]
    assert summary_data["mongodb"]["hosts"] == "mongo.internal:27017"
    assert summary_data["mongodb"]["tls"] is True
    assert summary_data["redis"]["host"] == "redis.internal"
    assert summary_data["redis"]["port"] == 6380
    listed = {item["id"]: item for item in models_data["models"]}
    assert listed["qwen-flash"]["available"] is True
    assert listed["deepseek-v4-flash"]["available"] is False
    assert listed["deepseek-v4-flash"]["availability_reason"] == "missing_api_key"
    rendered = json.dumps({"summary": summary_data, "models": models_data}, ensure_ascii=False)
    for secret in ("db-password-secret", "redis-password-secret", "dashscope-api-secret"):
        assert secret not in rendered
    assert "mongodb://" not in rendered


def test_config_health_and_explicit_test_endpoints(tmp_path, monkeypatch):
    settings = configure_test_settings(monkeypatch, tmp_path)
    application = FastAPI()
    application.include_router(config_api.router, prefix="/api/config")
    application.dependency_overrides[config_api.get_current_user_id] = lambda: "local"
    client = TestClient(application)
    health_payload = {"ready": True, "ready_for_research": True, "components": {}}
    test_payload = {"target": "model", "ok": True, "status": "ok", "latency_ms": 12}

    with patch.object(config_api, "get_settings", return_value=settings), \
         patch.object(config_api, "build_runtime_health", new=AsyncMock(return_value=health_payload)), \
         patch.object(config_api, "test_config_connection", new=AsyncMock(return_value=test_payload)) as tester:
        health = client.get("/api/config/health")
        tested = client.post("/api/config/test", json={"target": "model", "model_id": "qwen-flash"})

    assert health.status_code == 200
    assert health.json()["data"]["ready"] is True
    assert tested.status_code == 200
    assert tested.json()["data"]["ok"] is True
    tester.assert_awaited_once_with(settings, target="model", model_id="qwen-flash")


def test_health_and_readiness_use_distinct_liveness_and_component_state():
    application = main_module.create_app()
    client = TestClient(application)

    assert client.get("/health").status_code == 200
    ready = {"ready": True, "ready_for_research": False, "components": {}}
    with patch.object(main_module, "build_runtime_health", new=AsyncMock(return_value=ready)):
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["data"]["ready_for_research"] is False

    with patch.object(main_module, "build_runtime_health", new=AsyncMock(return_value={"ready": False})):
        unavailable = client.get("/health/ready")
    assert unavailable.status_code == 503
    assert unavailable.json()["data"]["ready"] is False


def test_config_api_reuses_optional_api_key_authentication(tmp_path, monkeypatch):
    settings = configure_test_settings(monkeypatch, tmp_path, RESEARCH_API_KEY="configured-api-key")
    application = FastAPI()
    application.include_router(config_api.router, prefix="/api/config")
    client = TestClient(application)

    with patch.object(auth_module, "get_settings", return_value=settings), \
         patch.object(config_api, "get_settings", return_value=settings):
        denied = client.get("/api/config/summary")
        allowed = client.get("/api/config/summary", headers={"X-API-Key": "configured-api-key"})

    assert denied.status_code == 401
    assert allowed.status_code == 200


def test_runtime_health_reports_indexes_data_source_and_tool_bindings(tmp_path, monkeypatch):
    settings = configure_test_settings(monkeypatch, tmp_path, RESEARCH_DEMO_MODE=False)
    database = mongomock.MongoClient(tz_aware=True).multi_agent_research
    ensure_indexes(database)
    MongoToolBindings(database).seed_market_analyst()
    database["research_data_sync_runs"].insert_one({
        "source": "akshare",
        "status": "completed_with_warnings",
        "symbol": "600519",
        "analysis_date": "2026-12-24",
        "counts": {"stock_daily_quotes": 120},
        "config": {"quote_lookback_days": 1861},
        "warnings": ["stock_news_em:TimeoutError"],
        "started_at": datetime(2026, 12, 24, tzinfo=timezone.utc),
        "finished_at": datetime(2026, 12, 24, 0, 1, tzinfo=timezone.utc),
    })
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)

    report = asyncio.run(config_service.build_runtime_health(
        settings,
        database=database,
        redis_client=redis,
    ))

    assert report["ready"] is True
    assert report["ready_for_research"] is True
    assert report["ready_for_memory"] is True
    assert report["components"]["mongodb"]["status"] == "ok"
    assert report["components"]["redis"]["status"] == "ok"
    assert report["components"]["indexes"]["status"] == "ok"
    sync = report["components"]["data_source"]["last_sync"]
    assert sync["symbol"] == "600519"
    assert sync["counts"]["stock_daily_quotes"] == 120
    assert sync["config"]["quote_lookback_days"] == 1861
    assert report["components"]["tool_bindings"]["initialized"] is True
    assert report["config_version"]


def test_mongo_and_redis_failures_have_stable_error_categories_and_redaction(tmp_path, monkeypatch):
    settings = configure_test_settings(monkeypatch, tmp_path)

    class FailingDatabase:
        def __init__(self, error):
            self.error = error

        def command(self, *_args, **_kwargs):
            raise self.error

    mongo_cases = [
        (OperationFailure("authentication failed password=db-secret", code=18), "auth_failed"),
        (ServerSelectionTimeoutError("timeout db-secret"), "timeout"),
        (ConnectionFailure("unreachable db-secret"), "unreachable"),
    ]
    for error, expected in mongo_cases:
        result = config_service.check_mongodb(settings, database=FailingDatabase(error))
        assert result["ok"] is False
        assert result["error_category"] == expected
        assert "db-secret" not in json.dumps(result)

    redis_cases = [
        (redis_exceptions.AuthenticationError("bad redis-secret"), "auth_failed"),
        (redis_exceptions.TimeoutError("timeout redis-secret"), "timeout"),
        (redis_exceptions.ConnectionError("down redis-secret"), "unreachable"),
    ]
    for error, expected in redis_cases:
        client = SimpleNamespace(ping=AsyncMock(side_effect=error))
        result = asyncio.run(config_service.check_redis(settings, redis_client=client))
        assert result["ok"] is False
        assert result["error_category"] == expected
        assert "redis-secret" not in json.dumps(result)


def test_model_connection_test_is_explicit_minimal_and_does_not_call_when_key_missing(tmp_path, monkeypatch):
    missing = configure_test_settings(monkeypatch, tmp_path, DASHSCOPE_API_KEY="", DEEPSEEK_API_KEY="")
    with patch.object(config_service, "create_research_chat_model") as factory:
        result = asyncio.run(config_service.test_config_connection(
            missing, target="model", model_id="deepseek-v4-flash",
        ))
    assert result["ok"] is False
    assert result["error_category"] == "missing_api_key"
    factory.assert_not_called()

    available = configure_test_settings(monkeypatch, tmp_path, DEEPSEEK_API_KEY="deepseek-test-secret")
    fake_client = MagicMock()
    fake_client.max_tokens = 4000
    fake_client.invoke.return_value = AIMessage(
        content="OK", response_metadata={"finish_reason": "stop"},
    )
    copied = MagicMock()
    copied.invoke.return_value = fake_client.invoke.return_value
    fake_client.model_copy.return_value = copied
    with patch.object(config_service, "create_research_chat_model", return_value=fake_client) as factory:
        result = asyncio.run(config_service.test_config_connection(
            available, target="model", model_id="deepseek-v4-flash",
        ))
    assert result["ok"] is True
    factory.assert_called_once_with("deepseek-v4-flash")
    fake_client.model_copy.assert_called_once_with(update={"max_tokens": 128})
    sent = copied.invoke.call_args.args[0]
    assert len(sent) == 1
    assert sent[0].content == "Reply with OK."
    assert "deepseek-test-secret" not in json.dumps(result)


def test_indexes_are_created_idempotently_and_equivalent_indexes_are_recognized():
    database = mongomock.MongoClient().multi_agent_research

    assert inspect_indexes(database)["status"] == "missing"
    first = ensure_indexes(database)
    second = ensure_indexes(database)
    assert first == second
    inspected = inspect_indexes(database)
    assert inspected["status"] == "ok"
    assert ARCHIVE_INDEX_NAME in inspected["collections"][ARCHIVES]
    assert len(database[ARCHIVES].index_information()) == 2

    equivalent = mongomock.MongoClient().multi_agent_research
    equivalent[ARCHIVES].create_index(
        [("owner", 1), ("created_at", -1), ("_id", -1)],
        name="alternate_name",
    )
    assert "research_report_archives.owner_created_at_id" not in inspect_indexes(equivalent)["missing"]


def test_task_snapshot_and_worker_config_mismatch_rejection():
    database = mongomock.MongoClient(tz_aware=True).multi_agent_research
    payload = ResearchTaskRequest(
        symbol="600519",
        analysis_date="2026-12-24",
        model="qwen-flash",
    )
    first = Settings(MODEL_CONFIG_PATH=MODELS_PATH, MARKET_ANALYST_LOOKBACK_DAYS=60)
    second = first.model_copy(update={"MARKET_ANALYST_LOOKBACK_DAYS": 90})
    task_id = "config-mismatch-task"

    with patch.object(task_executor, "get_settings", return_value=first):
        document = create_task_document(task_id, "local", payload)
    assert document["config_version"]
    assert set(document["resolved_models"].values()) == {"qwen-flash"}
    assert document["model_settings"]["config_version"] == document["config_version"]
    analyst_parameters = document["model_settings"]["resolved_model_parameters"]["analyst"]
    assert analyst_parameters["model_id"] == "qwen-flash"
    assert analyst_parameters["max_tokens"] == 6000
    assert analyst_parameters["token_param"] == "max_completion_tokens"
    assert "api_key" not in json.dumps(analyst_parameters).lower()
    database[RESEARCH_COLLECTION].insert_one(document)

    with patch.object(task_executor, "get_settings", return_value=second), \
         patch.object(task_executor, "build_live_research_engine") as build:
        with pytest.raises(ResearchTaskExecutionError) as error:
            execute_research_task(database, task_id, payload)

    assert error.value.error_code == "config_mismatch"
    build.assert_not_called()
    persisted = database[RESEARCH_COLLECTION].find_one({"_id": task_id})
    assert persisted["status"] == "failed"
    assert persisted["error_code"] == "config_mismatch"


def test_submit_rejects_unavailable_and_unknown_models_before_queueing(tmp_path, monkeypatch):
    settings = configure_test_settings(monkeypatch, tmp_path, DASHSCOPE_API_KEY="", DEEPSEEK_API_KEY="")
    queue = StubQueue()
    database = mongomock.MongoClient().multi_agent_research
    application = FastAPI()
    application.state.task_queue = queue
    application.include_router(research_api.router, prefix="/api/research")
    application.dependency_overrides[research_api.get_current_user_id] = lambda: "local"
    application.dependency_overrides[research_api.get_mongo_db_sync] = lambda: database
    client = TestClient(application)
    payload = {
        "symbol": "600519",
        "analysis_date": "2026-12-24",
        "model": "qwen-flash",
        "enabled_analysts": ["market_analyst"],
    }

    with patch.object(research_api, "get_settings", return_value=settings), \
         patch.object(task_executor, "get_settings", return_value=settings):
        missing_key = client.post("/api/research/tasks", json=payload)
        unknown = client.post("/api/research/tasks", json={**payload, "model": "not-configured"})

    assert missing_key.status_code == 503
    assert "API Key" in missing_key.json()["detail"]
    assert unknown.status_code == 422
    assert queue.enqueued == []
    assert database[RESEARCH_COLLECTION].count_documents({}) == 0

def test_research_meta_marks_missing_key_models_unavailable(tmp_path, monkeypatch):
    from research_engine.model_catalog import load_model_catalog

    settings = configure_test_settings(
        monkeypatch, tmp_path, DASHSCOPE_API_KEY="", DEEPSEEK_API_KEY="",
    )
    application = FastAPI()
    application.include_router(research_api.router, prefix="/api/research")
    client = TestClient(application)
    catalog = load_model_catalog(MODELS_PATH)

    with patch.object(research_api, "get_settings", return_value=settings), \
         patch.object(research_api, "get_model_catalog", return_value=catalog):
        response = client.get("/api/research/meta")

    assert response.status_code == 200
    models = {item["id"]: item for item in response.json()["data"]["models"]}
    assert models["qwen-flash"]["available"] is False
    assert models["qwen-flash"]["availability_reason"] == "missing_api_key"
