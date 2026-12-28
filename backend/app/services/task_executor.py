"""Execute one queued research task and persist its result and archive."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any

from openai import APIConnectionError, APIError, APIStatusError
from pymongo.database import Database
from research_engine.prompts.registry import active as active_prompts, use_release
from pymongo.errors import PyMongoError

from research_engine.assembly.demo import build_demo_research_engine
from research_engine.assembly.live import build_live_research_engine
from research_engine.assembly.model_client import (
    create_research_chat_model,
    describe_model_settings,
)
from research_engine.debate.opening import OPENING_NODES
from research_engine.model_catalog import (
    load_model_catalog,
    resolve_role_models,
    resolved_role_parameters,
)
from research_engine.persistence.reports import archive
from research_engine.persistence.research_tasks import RESEARCH_COLLECTION
from research_engine.risk.state import RISK_NODES
from research_engine.workflow.errors import WorkflowExecutionError
from research_engine.workflow.models import ResearchRequest
from research_engine.settings import config_version_for
from backend.app.core.config import get_settings
from backend.app.schemas import ResearchTaskRequest

logger = logging.getLogger(__name__)


class ResearchTaskExecutionError(RuntimeError):
    """A task failure with an explicit queue retry decision."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        error_code: str = "execution_failed",
        error_detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.error_code = error_code
        self.error_detail = error_detail


def _configuration_snapshot(
    payload: ResearchTaskRequest, settings: Any | None = None,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    settings = settings or get_settings()
    catalog = load_model_catalog(settings.MODEL_CONFIG_PATH)
    version = config_version_for(settings, catalog)
    resolved_models = resolve_role_models(catalog, requested_model=payload.model)
    model_settings = {
        "requested_model": payload.model,
        "resolved_models": resolved_models,
        "resolved_model_parameters": resolved_role_parameters(catalog, resolved_models),
        "config_version": version,
        "mode": "demo" if settings.RESEARCH_DEMO_MODE else "live",
    }
    return version, resolved_models, model_settings


def create_task_document(
    task_id: str, owner: str, payload: ResearchTaskRequest, *, settings: Any | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    config_version, resolved_models, initial_model_settings = _configuration_snapshot(payload, settings)
    return {
        "_id": task_id,
        "task_id": task_id,
        "owner": owner,
        "source": "research",
        "kind": "parallel_research",
        "status": "queued",
        **payload.model_dump(mode="json"),
        "config_version": config_version,
        "resolved_models": resolved_models,
        "node_status": payload.pending_nodes(),
        "model_settings": initial_model_settings,
        "reports": {},
        "branch_results": {},
        "errors": {},
        "error": None,
        "error_detail": None,
        "last_error": None,
        "execution_token": None,
        "execution_attempt": 0,
        "trader_investment_plan": "",
        "final_brief_metrics": None,
        "final_brief_error": None,
        "created_at": now,
        "updated_at": now,
    }


def _archive_if_terminal(database: Database, task: dict[str, Any]) -> None:
    if task.get("status") not in {"completed", "partial", "failed"}:
        return
    try:
        archive(database, task)
    except PyMongoError as exc:
        logger.exception("archive failed for terminal task %s", task.get("task_id"))
        raise ResearchTaskExecutionError(
            "研究任务已完成，但报告归档失败",
            retryable=True,
            error_code="archive_failed",
        ) from exc


def _update_filter(task_id: str, token: str | None) -> dict[str, Any]:
    query: dict[str, Any] = {"_id": task_id}
    if token:
        query["execution_token"] = token
    return query


def _persist_failure(
    collection,
    task_id: str,
    token: str | None,
    *,
    status: str,
    error: str,
    error_detail: dict[str, Any] | None,
    node_status: dict[str, str],
    error_code: str,
) -> None:
    try:
        collection.update_one(
            _update_filter(task_id, token),
            {"$set": {
                "status": status,
                "error": error,
                "last_error": error,
                "error_detail": error_detail,
                "error_code": error_code,
                "node_status": node_status,
                "updated_at": datetime.now(timezone.utc),
            }},
        )
    except PyMongoError:
        logger.exception("Unable to persist failure for research task %s", task_id)


def execute_research_task(
    database: Database,
    task_id: str,
    payload: ResearchTaskRequest,
    *,
    owner: str = "local",
    worker_id: str | None = None,
    attempt: int | None = None,
) -> dict[str, Any]:
    """Run one task idempotently.

    Terminal tasks are returned without re-running the workflow. A stale worker
    whose execution token was replaced cannot overwrite the newer attempt.
    """

    collection = database[RESEARCH_COLLECTION]
    task = collection.find_one({"_id": task_id})
    if not task:
        raise ResearchTaskExecutionError("研究任务不存在", error_code="task_missing")
    if task.get("status") in {"completed", "partial", "failed"}:
        _archive_if_terminal(database, task)
        return task

    settings = get_settings()
    token = f"{worker_id}:{attempt}" if worker_id and attempt is not None else None
    claimed = collection.update_one(
        {"_id": task_id, "status": {"$in": ["queued", "pending", "running"]}},
        {"$set": {
            "status": "running",
            "execution_token": token,
            "execution_worker_id": worker_id,
            "execution_attempt": attempt or 0,
            "updated_at": datetime.now(timezone.utc),
        }},
    )
    if not claimed.modified_count:
        current = collection.find_one({"_id": task_id})
        if not current:
            raise ResearchTaskExecutionError("研究任务不存在", error_code="task_missing")
        if current.get("status") in {"completed", "partial", "failed"}:
            _archive_if_terminal(database, current)
            return current
        if token:
            raise ResearchTaskExecutionError(
                "研究任务执行租约已失效",
                retryable=False,
                error_code="lease_lost",
            )

    node_status = dict(task.get("node_status") or payload.pending_nodes())

    def save_progress(statuses: dict[str, str]) -> None:
        node_status.update(statuses)
        if statuses.get("start") == "completed":
            for analyst in payload.enabled_analysts:
                if node_status.get(analyst) == "pending":
                    node_status[analyst] = "running"
        result = collection.update_one(
            _update_filter(task_id, token),
            {"$set": {
                "node_status": node_status,
                "updated_at": datetime.now(timezone.utc),
            }},
        )
        if token and not result.modified_count:
            raise ResearchTaskExecutionError(
                "研究任务执行租约已失效",
                retryable=False,
                error_code="lease_lost",
            )

    error: str | None = None
    error_detail: dict[str, Any] | None = None
    error_code = "execution_failed"
    retryable = False
    config_mismatch = False
    current_config_version: str | None = None
    resolved_models = dict(task.get("resolved_models") or {})

    try:
        revision = task.get("prompt_revision") or active_prompts(database)["revision"]
        current_config_version = config_version_for(settings)
        task_config_version = task.get("config_version")
        if task_config_version and task_config_version != current_config_version:
            config_mismatch = True
            raise ValueError("研究任务配置版本与当前服务不一致，请确认后端与 Worker 使用相同配置并重启")
        if not resolved_models:
            catalog = load_model_catalog(getattr(settings, "MODEL_CONFIG_PATH", None))
            resolved_models = resolve_role_models(catalog, requested_model=payload.model)
        if settings.RESEARCH_DEMO_MODE:
            demo_models = dict.fromkeys(OPENING_NODES, None) if payload.with_researchers else None
            engine = build_demo_research_engine(
                enabled_analysts=payload.enabled_analysts,
                researcher_models=demo_models,
                with_manager=payload.with_manager,
                manager_model=None if payload.with_manager else None,
                risk_models=dict.fromkeys(RISK_NODES, None) if payload.with_risk else None,
                risk_self_debate_model=None,
                with_risk_manager=payload.with_risk,
                risk_manager_model=None,
                with_final_brief=payload.with_final_brief,
                final_brief_model=None,
            )
            model_settings: dict[str, Any] = {"mode": "demo"}
        else:
            model = create_research_chat_model(payload.model)
            models = {name: model for name in payload.enabled_analysts}
            engine = build_live_research_engine(
                database,
                models=models,
                with_manager=payload.with_manager,
                manager_model=model if payload.with_manager else None,
                risk_models=dict.fromkeys(RISK_NODES, model) if payload.with_risk else None,
                with_risk_manager=payload.with_risk,
                risk_manager_model=model if payload.with_risk else None,
                with_final_brief=payload.with_final_brief,
                final_brief_model=model if payload.with_final_brief else None,
                enabled_analysts=payload.enabled_analysts,
                lookback_days=settings.MARKET_ANALYST_LOOKBACK_DAYS,
                memory_owner=f"user:{task.get('owner') or owner}" if payload.with_reflection else None,
                researcher_models={name: model for name in OPENING_NODES} if payload.with_researchers else None,
            )
            model_settings = {
                "analysts": {name: describe_model_settings(model) for name in payload.enabled_analysts},
                "model": payload.model,
            }
        merged_runtime_settings = {
            **(task.get("model_settings") or {}),
            **model_settings,
            "requested_model": payload.model,
            "resolved_models": resolved_models,
            "config_version": current_config_version,
        }
        collection.update_one(
            _update_filter(task_id, token),
            {"$set": {
                "model_settings": merged_runtime_settings,
                "prompt_revision": revision,
                "resolved_models": resolved_models,
                "config_version": current_config_version,
                "updated_at": datetime.now(timezone.utc),
            }},
        )
        request = ResearchRequest(
            symbol=payload.symbol,
            analysis_date=payload.analysis_date,
            enabled_analysts=payload.enabled_analysts,
            research_depth=payload.research_depth,
            risk_self_debate=payload.risk_self_debate,
        )
        with use_release(database, revision):
            result = engine.run(request, task_id=task_id, on_progress=save_progress)
    except ResearchTaskExecutionError:
        raise
    except WorkflowExecutionError as exc:
        error = str(exc)
        error_detail = exc.to_dict()
        error_code = exc.category
        retryable = bool(exc.retryable)
    except APIError as exc:
        error = f"模型请求失败（{type(exc).__name__}）"
        error_code = "model_api"
        if isinstance(exc, APIConnectionError):
            retryable = True
        elif isinstance(exc, APIStatusError):
            retryable = exc.status_code in {408, 409, 429} or exc.status_code >= 500
        else:
            retryable = False
    except PyMongoError:
        logger.exception("MongoDB error running research task %s", task_id)
        error = "无法读取或保存研究任务，请检查 MongoDB 连接"
        error_code = "database_error"
        retryable = True
    except (TimeoutError, ConnectionError) as exc:
        error = f"外部服务暂时不可用（{type(exc).__name__}）"
        error_code = "temporary_network"
        retryable = True
    except (RuntimeError, ValueError) as exc:
        error = str(exc)
        error_code = "config_mismatch" if config_mismatch else "invalid_configuration"
    except Exception:
        logger.exception("Unexpected error running research task %s", task_id)
        error = "研究任务执行失败，请查看服务日志"
        error_code = "unexpected_error"
        retryable = True

    if error is not None:
        _persist_failure(
            collection,
            task_id,
            token,
            status="queued" if retryable else "failed",
            error=error,
            error_detail=error_detail,
            node_status=node_status,
            error_code=error_code,
        )
        if not retryable:
            failed_task = collection.find_one({"_id": task_id})
            if failed_task:
                try:
                    archive(database, failed_task)
                except PyMongoError:
                    logger.exception("Unable to archive failed research task %s", task_id)
        raise ResearchTaskExecutionError(
            error,
            retryable=retryable,
            error_code=error_code,
            error_detail=error_detail,
        )

    result_data = result.model_dump(mode="json")
    merged_model_settings = {
        **(task.get("model_settings") or {}),
        **(result_data.get("model_settings") or {}),
        "requested_model": payload.model,
        "resolved_models": resolved_models,
        "config_version": task.get("config_version") or current_config_version,
        **({"mode": "demo"} if settings.RESEARCH_DEMO_MODE else {"mode": "live"}),
    }
    update = {
        **result_data,
        "model": payload.model,
        "config_version": task.get("config_version") or current_config_version,
        "resolved_models": resolved_models,
        "lookback_days": settings.MARKET_ANALYST_LOOKBACK_DAYS,
        "error": None,
        "last_error": None,
        "error_detail": None,
        "error_code": None,
        "model_settings": merged_model_settings,
        "updated_at": datetime.now(timezone.utc),
    }
    updated = collection.update_one(_update_filter(task_id, token), {"$set": update})
    if token and not updated.modified_count:
        current = collection.find_one({"_id": task_id}) or {}
        if current.get("status") in {"completed", "partial"}:
            _archive_if_terminal(database, current)
        return current
    final = collection.find_one({"_id": task_id}) or {}
    _archive_if_terminal(database, final)
    return final
