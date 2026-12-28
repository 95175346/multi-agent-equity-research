"""Safe configuration summaries, health checks, and explicit connection tests."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Mapping

from pymongo import MongoClient
from pymongo.errors import (
    ConfigurationError,
    ConnectionFailure,
    NetworkTimeout,
    OperationFailure,
    PyMongoError,
    ServerSelectionTimeoutError,
)
from redis import exceptions as redis_exceptions
from redis.asyncio import Redis

from research_engine.assembly.model_client import (
    create_research_chat_model,
    get_embedding_api_key,
    get_embedding_config,
)
from research_engine.model_catalog import (
    ModelCatalogError,
    embedding_availability,
    load_model_catalog,
    model_availability,
    safe_catalog_view,
)
from research_engine.persistence.indexes import inspect_indexes
from research_engine.settings import Settings, config_version_for
from backend.app.core.database import get_mongo_db_sync

_PROBE_TIMEOUT_MS = 2500


def _latency_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _error_category(exc: BaseException) -> str:
    if isinstance(exc, (ServerSelectionTimeoutError, NetworkTimeout)):
        return "timeout"
    if isinstance(exc, ConfigurationError):
        return "invalid_configuration"
    if isinstance(exc, OperationFailure):
        text = str(exc).lower()
        return "auth_failed" if (exc.code in {13, 18} or "auth" in text) else "operation_failed"
    if isinstance(exc, (ConnectionFailure, OSError)):
        return "unreachable"
    if isinstance(exc, PyMongoError):
        return "database_error"
    return "unexpected_error"


def _redis_error_category(exc: BaseException) -> str:
    if isinstance(exc, redis_exceptions.AuthenticationError):
        return "auth_failed"
    if isinstance(exc, (redis_exceptions.TimeoutError, TimeoutError)):
        return "timeout"
    if isinstance(exc, (redis_exceptions.ConnectionError, OSError)):
        return "unreachable"
    if isinstance(exc, redis_exceptions.RedisError):
        return "redis_error"
    return "unexpected_error"


_MESSAGES = {
    "invalid_configuration": "连接配置格式无效，请检查环境变量",
    "not_configured": "相关组件尚未配置",
    "auth_failed": "认证失败，请检查用户名、密码或 API Key",
    "unreachable": "服务不可达，请检查地址、网络或容器状态",
    "timeout": "连接超时，请检查网络或服务状态",
    "operation_failed": "服务操作失败，请检查权限或配置",
    "database_error": "数据库连接失败，请检查 MongoDB 服务状态",
    "redis_error": "Redis 连接失败，请检查 Redis 服务状态",
    "rate_limited": "模型供应商触发限流，请稍后重试",
    "provider_unavailable": "模型供应商暂时不可用，请稍后重试",
    "missing_api_key": "缺少对应的 API Key 环境变量",
    "model_not_found": "模型不存在或已禁用",
    "invalid_model_catalog": "模型目录不存在或格式无效",
    "invalid_response": "服务返回了无效响应",
    "unexpected_error": "连接测试发生未分类错误",
}


def _failure(target: str, exc: BaseException, started: float, *, category: str | None = None,
             model_id: str | None = None) -> dict[str, Any]:
    error_category = category or "unexpected_error"
    result: dict[str, Any] = {
        "target": target,
        "ok": False,
        "status": "failed",
        "latency_ms": _latency_ms(started),
        "error_category": error_category,
        "message": _MESSAGES.get(error_category, _MESSAGES["unexpected_error"]),
        "error_type": type(exc).__name__,
    }
    if model_id:
        result["model_id"] = model_id
    return result


def _safe_catalog(settings: Settings) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    try:
        catalog = load_model_catalog(settings.MODEL_CONFIG_PATH)
        return catalog, None
    except ModelCatalogError as exc:
        return None, {
            "target": "model_catalog",
            "ok": False,
            "status": "failed",
            "error_category": "invalid_model_catalog",
            "message": _MESSAGES["invalid_model_catalog"],
            "error_type": type(exc).__name__,
        }


def _catalog_summary(catalog: Mapping[str, Any] | None, settings: Settings) -> dict[str, Any]:
    if not catalog:
        return {
            "status": "failed",
            "version": None,
            "default_model": None,
            "reflection_model": None,
            "roles": {},
            "model_ids": [],
            "providers": [],
            "embedding": {},
        }
    view = safe_catalog_view(catalog, demo_mode=settings.RESEARCH_DEMO_MODE, settings=settings)
    return {
        "status": "ok",
        "version": view.get("version"),
        "default_model": view.get("default_model"),
        "reflection_model": view.get("reflection_model"),
        "reflection_available": view.get("reflection_available"),
        "roles": view.get("roles") or {},
        "model_ids": [item["id"] for item in view.get("models") or []],
        "providers": [
            {key: provider.get(key) for key in ("id", "type", "configured", "requires_api_key")}
            for provider in view.get("providers") or []
        ],
        "embedding": {
            key: (view.get("embedding") or {}).get(key)
            for key in ("provider", "model_name", "dimensions", "available", "availability_reason")
        },
    }


def build_config_summary(settings: Settings | None = None) -> dict[str, Any]:
    current = settings or _settings()
    catalog, catalog_error = _safe_catalog(current)
    try:
        version = config_version_for(current, catalog) if catalog is not None else None
    except (ModelCatalogError, ValueError):
        version = None
    return {
        "app_name": current.APP_NAME,
        "app_version": current.APP_VERSION,
        "config_version": version,
        "requires_restart": True,
        "reload_scope": "MongoDB、Redis、模型目录和环境变量修改后需重启 backend 与 worker",
        "mongodb": current.mongo_endpoint_summary(),
        "redis": current.redis_endpoint_summary(),
        "queue": {
            "visibility_timeout_seconds": current.QUEUE_VISIBILITY_TIMEOUT_SECONDS,
            "max_attempts": current.QUEUE_MAX_ATTEMPTS,
            "poll_interval_seconds": current.QUEUE_POLL_INTERVAL_SECONDS,
            "cleanup_interval_seconds": current.QUEUE_CLEANUP_INTERVAL_SECONDS,
        },
        "research": {
            "demo_mode": current.RESEARCH_DEMO_MODE,
            "market_analyst_lookback_days": current.MARKET_ANALYST_LOOKBACK_DAYS,
        },
        "data_source": {
            "name": "akshare",
            "enabled": current.AKSHARE_ENABLED,
            "timeout_seconds": current.AKSHARE_TIMEOUT_SECONDS,
            "max_retries": current.AKSHARE_MAX_RETRIES,
            "market_lookback_days": current.MARKET_ANALYST_LOOKBACK_DAYS,
            "quote_lookback_days": current.DATA_QUOTE_LOOKBACK_DAYS,
            "financial_years": current.DATA_FINANCIAL_YEARS,
            "news_window_days": current.DATA_NEWS_WINDOW_DAYS,
        },
        "model_catalog": _catalog_summary(catalog, current),
        **({"model_catalog_error": catalog_error} if catalog_error else {}),
    }


def _settings() -> Settings:
    # Imported through a small seam so tests can patch the canonical provider.
    from research_engine.settings import get_settings

    return get_settings()


def build_models_payload(settings: Settings | None = None) -> dict[str, Any]:
    current = settings or _settings()
    catalog, error = _safe_catalog(current)
    if catalog is None:
        return {
            "status": "failed",
            "error": error,
            "default_model": None,
            "reflection_model": None,
            "roles": {},
            "providers": [],
            "models": [],
            "embedding": {},
        }
    view = safe_catalog_view(catalog, demo_mode=current.RESEARCH_DEMO_MODE, settings=current)
    return {
        "status": "ok",
        "version": view.get("version"),
        "default_model": view.get("default_model"),
        "reflection_model": view.get("reflection_model"),
        "roles": view.get("roles") or {},
        "providers": view.get("providers") or [],
        "models": view.get("models") or [],
        "embedding": view.get("embedding") or {},
        "base_urls": view.get("base_urls") or {},
    }


def check_mongodb(settings: Settings, *, database=None) -> dict[str, Any]:
    started = time.perf_counter()
    client = None
    try:
        if database is None:
            client = MongoClient(
                settings.MONGODB_URI,
                serverSelectionTimeoutMS=_PROBE_TIMEOUT_MS,
                connectTimeoutMS=_PROBE_TIMEOUT_MS,
                socketTimeoutMS=_PROBE_TIMEOUT_MS,
                tz_aware=True,
            )
            database = client[settings.MONGODB_DATABASE]
        if hasattr(database, "command"):
            database.command("ping")
        else:
            database.client.admin.command("ping")
        database_exists = None
        try:
            names = database.client.list_database_names()
            database_exists = settings.MONGODB_DATABASE in names
        except Exception:
            # A restricted deployment may allow ping but not listDatabases.
            database_exists = None
        return {
            "target": "mongodb",
            "ok": True,
            "status": "ok",
            "latency_ms": _latency_ms(started),
            "database": settings.MONGODB_DATABASE,
            "database_exists": database_exists,
        }
    except Exception as exc:
        return _failure("mongodb", exc, started, category=_error_category(exc))
    finally:
        if client is not None:
            client.close()


async def check_redis(settings: Settings, *, redis_client: Redis | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    client = redis_client
    owns_client = client is None
    try:
        if client is None:
            client = Redis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=_PROBE_TIMEOUT_MS / 1000,
                socket_timeout=_PROBE_TIMEOUT_MS / 1000,
            )
        await client.ping()
        return {
            "target": "redis",
            "ok": True,
            "status": "ok",
            "latency_ms": _latency_ms(started),
            "db": int(settings.redis_endpoint_summary()["db"]),
        }
    except Exception as exc:
        return _failure("redis", exc, started, category=_redis_error_category(exc))
    finally:
        if owns_client and client is not None:
            await client.aclose()


def _latest_sync(database) -> dict[str, Any] | None:
    if database is None:
        return None
    try:
        row = database["research_data_sync_runs"].find_one(
            {}, {"_id": 0}, sort=[("finished_at", -1), ("started_at", -1)]
        )
    except PyMongoError:
        return None
    if not isinstance(row, Mapping):
        return None
    def iso(value: Any) -> Any:
        return value.isoformat() if hasattr(value, "isoformat") else value
    return {
        "source": row.get("source"),
        "symbol": row.get("symbol"),
        "analysis_date": row.get("analysis_date"),
        "status": row.get("status") or ("completed_with_warnings" if row.get("warnings") else "completed"),
        "started_at": iso(row.get("started_at")),
        "finished_at": iso(row.get("finished_at")),
        "counts": row.get("counts") or {},
        "config": row.get("config") or {},
        "warnings": list(row.get("warnings") or []),
    }


def _tool_binding_status(database) -> dict[str, Any]:
    if database is None:
        return {"initialized": False, "status": "database_unavailable"}
    try:
        from research_engine.tools.identifiers import MARKET_ANALYST_ID

        row = database["research_tool_bindings"].find_one(
            {"_id": MARKET_ANALYST_ID}, {"enabled": 1, "tool_ids": 1}
        )
    except PyMongoError:
        return {"initialized": False, "status": "database_error"}
    if not isinstance(row, Mapping):
        return {"initialized": False, "status": "not_initialized"}
    return {
        "initialized": True,
        "status": "ok" if row.get("enabled") is True else "disabled",
        "enabled": row.get("enabled") is True,
        "tool_ids": list(row.get("tool_ids") or []),
    }


async def build_runtime_health(
    settings: Settings | None = None,
    *,
    database=None,
    redis_client: Redis | None = None,
) -> dict[str, Any]:
    current = settings or _settings()
    catalog, catalog_error = _safe_catalog(current)
    mongo_error: BaseException | None = None
    if database is None:
        try:
            database = get_mongo_db_sync()
        except Exception as exc:
            mongo_error = exc
    if mongo_error is not None:
        mongo = _failure("mongodb", mongo_error, time.perf_counter(), category=_error_category(mongo_error))
    else:
        mongo = await asyncio.to_thread(check_mongodb, current, database=database) if database is not None else check_mongodb(current)
    redis = await check_redis(current, redis_client=redis_client)
    indexes = inspect_indexes(database) if database is not None and mongo.get("ok") else {
        "status": "unavailable",
        "missing": [],
        "collections": {},
    }
    models: dict[str, Any] = {"default": None, "reflection": None, "roles": {}}
    embedding_info: dict[str, Any] = {}
    model_catalog_info: dict[str, Any] = catalog_error or {"target": "model_catalog", "ok": True, "status": "ok"}
    if catalog is not None:
        default_id = catalog.get("default_model")
        reflection_id = catalog.get("reflection_model")
        default_available, default_reason = model_availability(
            catalog, default_id, demo_mode=current.RESEARCH_DEMO_MODE, settings=current,
        )
        reflection_available, reflection_reason = (
            model_availability(
                catalog, reflection_id, demo_mode=current.RESEARCH_DEMO_MODE, settings=current,
            )
            if reflection_id else (False, "not_configured")
        )
        models = {
            "default": {"model_id": default_id, "available": default_available, "availability_reason": default_reason},
            "reflection": {"model_id": reflection_id, "available": reflection_available, "availability_reason": reflection_reason},
            "roles": {
                role: {
                    "model_id": model_id,
                    "available": model_availability(
                        catalog, model_id, demo_mode=current.RESEARCH_DEMO_MODE, settings=current,
                    )[0],
                }
                for role, model_id in (catalog.get("roles") or {}).items()
            },
        }
        embedding = catalog.get("embedding") or {}
        embedding_available, embedding_reason = embedding_availability(
            catalog, demo_mode=current.RESEARCH_DEMO_MODE, settings=current,
        )
        embedding_info = {
            "provider": embedding.get("provider"),
            "model_name": embedding.get("model_name"),
            "dimensions": embedding.get("dimensions"),
            "available": embedding_available,
            "availability_reason": embedding_reason,
        }
        model_catalog_info = {
            "target": "model_catalog",
            "ok": True,
            "status": "ok",
            "version": catalog.get("version"),
            "default_model": default_id,
            "reflection_model": reflection_id,
        }
    data_source_info = {
        "name": "akshare",
        "enabled": current.AKSHARE_ENABLED,
        "timeout_seconds": current.AKSHARE_TIMEOUT_SECONDS,
        "max_retries": current.AKSHARE_MAX_RETRIES,
        "market_lookback_days": current.MARKET_ANALYST_LOOKBACK_DAYS,
        "quote_lookback_days": current.DATA_QUOTE_LOOKBACK_DAYS,
        "financial_years": current.DATA_FINANCIAL_YEARS,
        "news_window_days": current.DATA_NEWS_WINDOW_DAYS,
        "last_sync": _latest_sync(database) if database is not None and mongo.get("ok") else None,
    }
    binding_info = _tool_binding_status(database) if database is not None and mongo.get("ok") else {
        "initialized": False, "status": "database_unavailable",
    }
    default_ready = bool(models.get("default", {}).get("available")) if models.get("default") else False
    memory_ready = bool(models.get("reflection", {}).get("available")) and bool(embedding_info.get("available"))
    warnings: list[str] = []
    if not current.RESEARCH_DEMO_MODE and models.get("default") and not default_ready:
        warnings.append("默认模型缺少 API Key")
    if catalog is not None and not memory_ready:
        warnings.append("反思模型或 Embedding 尚未就绪，记忆功能会降级")
    if indexes.get("status") not in {"ok", "unavailable"}:
        warnings.append("数据库索引尚未完整初始化")
    if data_source_info.get("last_sync") is None:
        warnings.append("尚未记录 AKShare 数据初始化任务")
    if binding_info.get("status") in {"not_initialized", "disabled", "database_error"}:
        warnings.append("市场分析师工具绑定尚未就绪")
    ready = bool(
        mongo.get("ok")
        and redis.get("ok")
        and catalog is not None
        and indexes.get("status") == "ok"
    )
    ready_for_research = bool(ready and (current.RESEARCH_DEMO_MODE or default_ready))
    try:
        version = config_version_for(current, catalog) if catalog is not None else None
    except (ModelCatalogError, ValueError):
        version = None
    return {
        "ready": ready,
        "ready_for_research": ready_for_research,
        "ready_for_memory": bool(ready and memory_ready),
        "config_version": version,
        "components": {
            "mongodb": mongo,
            "redis": redis,
            "model_catalog": model_catalog_info,
            "models": models,
            "embedding": embedding_info,
            "indexes": indexes,
            "data_source": data_source_info,
            "tool_bindings": binding_info,
        },
        "warnings": warnings,
    }


def _model_error_category(exc: BaseException) -> str:
    name = type(exc).__name__
    if name in {"AuthenticationError", "PermissionDeniedError"}:
        return "auth_failed"
    if name in {"APITimeoutError", "TimeoutError"} or isinstance(exc, TimeoutError):
        return "timeout"
    if name in {"RateLimitError"}:
        return "rate_limited"
    if name in {"APIConnectionError", "ConnectionError"} or isinstance(exc, ConnectionError):
        return "unreachable"
    status = getattr(exc, "status_code", None)
    if status == 401 or status == 403:
        return "auth_failed"
    if status == 429:
        return "rate_limited"
    if status and status >= 500:
        return "provider_unavailable"
    if isinstance(exc, ValueError):
        return "invalid_configuration"
    return "unexpected_error"


async def test_config_connection(
    settings: Settings,
    *,
    target: str,
    model_id: str | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    if target == "mongodb":
        result = await asyncio.to_thread(check_mongodb, settings)
        return {"ok": result.get("ok", False), **result}
    if target == "redis":
        result = await check_redis(settings)
        return {"ok": result.get("ok", False), **result}

    catalog, catalog_error = _safe_catalog(settings)
    if catalog is None:
        return {
            "target": target,
            "ok": False,
            "status": "failed",
            "latency_ms": _latency_ms(started),
            "error_category": "invalid_model_catalog",
            "message": _MESSAGES["invalid_model_catalog"],
        }
    if target == "embedding":
        available, reason = embedding_availability(
            catalog, demo_mode=settings.RESEARCH_DEMO_MODE, settings=settings,
        )
        if settings.RESEARCH_DEMO_MODE:
            return {"target": "embedding", "ok": True, "status": "demo_mode", "latency_ms": _latency_ms(started)}
        if not available:
            category = reason if reason in _MESSAGES else "missing_api_key"
            return {
                "target": "embedding", "ok": False, "status": "failed", "latency_ms": _latency_ms(started),
                "error_category": category, "message": _MESSAGES[category],
                "availability_reason": reason,
            }
        try:
            from mem0.configs.embeddings.base import BaseEmbedderConfig
            from mem0.embeddings.openai import OpenAIEmbedding

            embedding_config = get_embedding_config()
            embedder = OpenAIEmbedding(BaseEmbedderConfig(
                model=embedding_config["model_name"],
                api_key=get_embedding_api_key(embedding_config["provider"]),
                openai_base_url=embedding_config["base_url"],
                embedding_dims=embedding_config["dimensions"],
            ))
            embedder.client = embedder.client.with_options(timeout=10, max_retries=0)
            vector = await asyncio.to_thread(embedder.embed, "ping")
            if not isinstance(vector, list) or not vector:
                return {
                    "target": "embedding", "ok": False, "status": "failed",
                    "latency_ms": _latency_ms(started), "error_category": "invalid_response",
                    "message": _MESSAGES["invalid_response"],
                }
            return {
                "target": "embedding", "ok": True, "status": "ok",
                "latency_ms": _latency_ms(started), "dimensions": len(vector),
            }
        except Exception as exc:
            return _failure("embedding", exc, started, category=_model_error_category(exc))

    selected = model_id or catalog.get("default_model")
    if not selected or selected not in (catalog.get("models") or {}):
        return {
            "target": "model", "model_id": selected, "ok": False, "status": "failed",
            "latency_ms": _latency_ms(started), "error_category": "model_not_found",
            "message": _MESSAGES["model_not_found"],
        }
    model_config = (catalog.get("models") or {}).get(selected) or {}
    if not model_config.get("enabled", True):
        return {
            "target": "model", "model_id": selected, "ok": False, "status": "failed",
            "latency_ms": _latency_ms(started), "error_category": "model_not_found",
            "message": _MESSAGES["model_not_found"],
        }
    if settings.RESEARCH_DEMO_MODE:
        return {
            "target": "model", "model_id": selected, "ok": True, "status": "demo_mode",
            "latency_ms": _latency_ms(started),
        }
    available, reason = model_availability(catalog, selected, demo_mode=False, settings=settings)
    if not available:
        category = reason if reason in _MESSAGES else "missing_api_key"
        return {
            "target": "model", "model_id": selected, "ok": False, "status": "failed",
            "latency_ms": _latency_ms(started), "error_category": category,
            "message": _MESSAGES[category], "availability_reason": reason,
        }
    try:
        from langchain_core.messages import HumanMessage

        client = create_research_chat_model(selected)
        max_tokens = getattr(client, "max_tokens", None)
        if isinstance(max_tokens, int) and max_tokens > 128:
            client = client.model_copy(update={"max_tokens": 128})
        response = await asyncio.to_thread(client.invoke, [HumanMessage(content="Reply with OK.")])
        if response is None:
            return {
                "target": "model", "model_id": selected, "ok": False, "status": "failed",
                "latency_ms": _latency_ms(started), "error_category": "invalid_response",
                "message": _MESSAGES["invalid_response"],
            }
        content = getattr(response, "content", "")
        metadata = getattr(response, "response_metadata", {}) or {}
        if not str(content).strip() and not metadata.get("finish_reason"):
            return {
                "target": "model", "model_id": selected, "ok": False, "status": "failed",
                "latency_ms": _latency_ms(started), "error_category": "invalid_response",
                "message": _MESSAGES["invalid_response"],
            }
        return {
            "target": "model", "model_id": selected, "ok": True, "status": "ok",
            "latency_ms": _latency_ms(started), "finish_reason": metadata.get("finish_reason"),
        }
    except Exception as exc:
        return _failure("model", exc, started, category=_model_error_category(exc), model_id=selected)
