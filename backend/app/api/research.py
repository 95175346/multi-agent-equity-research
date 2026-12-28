"""HTTP API for single-stock multi-agent research tasks and reports."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pymongo.database import Database
from pymongo.errors import PyMongoError
from research_engine.prompts.registry import active as active_prompts

from research_engine.assembly.model_client import get_model_catalog
from research_engine.model_catalog import model_availability, safe_model_list
from research_engine.examples.fundamentals_sample import DEMO_REQUEST
from research_engine.persistence.reports import (
    ARCHIVES,
    fallback_markdown,
    manager_decision as _manager_decision,
    manager_fallback,
    markdown,
)
from research_engine.persistence.research_tasks import RESEARCH_COLLECTION
from research_engine.workflow.models import ANALYST_NAMES, SUPPORTED_ANALYST_NAMES
from backend.app.core.auth import get_current_user_id
from backend.app.core.config import get_settings
from backend.app.core.database import get_mongo_db_sync
from backend.app.core.response import ok
from backend.app.schemas import ResearchTaskRequest
from backend.app.services.queue import ResearchTaskQueue
from backend.app.services.task_executor import create_task_document

router = APIRouter()

_ANALYST_LABELS = {
    "market_analyst": "市场分析师",
    "fundamentals_analyst": "基本面分析师",
    "index_analyst": "大盘分析师",
    "sector_analyst": "板块分析师",
    "news_analyst": "新闻分析师",
    "social_analyst": "社交媒体分析师",
    "chip_analyst": "筹码分析师",
    "valuation_analyst": "估值分析师",
}

_REPORT_DOWNLOADS = {
    "market_report": ("market_analyst", "market-report"),
    "fundamentals_report": ("fundamentals_analyst", "fundamentals-report"),
    "index_report": ("index_analyst", "index-report"),
    "sector_report": ("sector_analyst", "sector-report"),
    "news_report": ("news_analyst", "news-report"),
    "sentiment_report": ("social_analyst", "sentiment-report"),
    "chip_report": ("chip_analyst", "chip-report"),
    "valuation_report": ("valuation_analyst", "valuation-report"),
    "risk_assessment": (None, "risk-assessment"),
    "risky_opinion": (None, "risky-opinion"),
    "safe_opinion": (None, "safe-opinion"),
    "neutral_opinion": (None, "neutral-opinion"),
}


async def get_task_queue(request: Request) -> ResearchTaskQueue:
    queue = getattr(request.app.state, "task_queue", None)
    if queue is None:
        raise HTTPException(status_code=503, detail="任务队列尚未初始化")
    return queue


def _read_owned_task(
    database: Database,
    task_id: UUID,
    owner: str,
    projection: dict | None = None,
) -> dict:
    try:
        task = database[RESEARCH_COLLECTION].find_one(
            {"_id": str(task_id), "owner": str(owner)},
            projection or {"_id": 0, "owner": 0},
        )
    except PyMongoError:
        raise HTTPException(status_code=503, detail="无法查询研究任务，请检查 MongoDB 连接") from None
    if task is None:
        raise HTTPException(status_code=404, detail="研究任务不存在")
    return task


def _attachment_headers(filename: str) -> dict[str, str]:
    return {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "private, no-store",
    }


@router.get("/meta")
def research_meta() -> dict:
    settings = get_settings()
    try:
        catalog = get_model_catalog()
    except ValueError:
        catalog = {"models": {}}
    models = [
        model for model in safe_model_list(
            catalog, demo_mode=settings.RESEARCH_DEMO_MODE, compact=True, settings=settings,
        )
        if model.get("id") in (catalog.get("models") or {})
        and (catalog.get("models") or {}).get(model["id"], {}).get("enabled", True)
    ]
    default_model = catalog.get("default_model") or (models[0]["id"] if models else None)
    return ok({
        "app_name": settings.APP_NAME,
        "frontend_title": settings.FRONTEND_TITLE,
        "default_model": default_model,
        "models": models,
        "analysts": [
            {
                "id": name,
                "label": _ANALYST_LABELS.get(name, name),
                "default": name in ANALYST_NAMES,
            }
            for name in SUPPORTED_ANALYST_NAMES
        ],
        "depths": ["快速", "基础", "标准", "深度", "全面"],
        "demo_mode": settings.RESEARCH_DEMO_MODE,
        "demo_fixture": (
            {
                "symbol": DEMO_REQUEST.symbol,
                "analysis_date": DEMO_REQUEST.requested_date.isoformat(),
            }
            if settings.RESEARCH_DEMO_MODE else None
        ),
    })


@router.post("/tasks", status_code=202)
async def submit_research_task(
    payload: ResearchTaskRequest,
    owner: str = Depends(get_current_user_id),
    database: Database = Depends(get_mongo_db_sync),
    queue: ResearchTaskQueue = Depends(get_task_queue),
) -> dict:
    if not owner:
        raise HTTPException(status_code=401, detail="无法识别当前用户")
    settings = get_settings()
    try:
        catalog = get_model_catalog()
    except ValueError:
        raise HTTPException(
            status_code=503,
            detail="模型目录无效，请检查 config/models.json 配置",
        ) from None
    available, availability_reason = model_availability(
        catalog,
        payload.model,
        demo_mode=settings.RESEARCH_DEMO_MODE,
        settings=settings,
    )
    if not available:
        reasons = {
            "unknown_model": "所选模型不存在",
            "disabled": "所选模型已禁用",
            "missing_api_key": "所选模型缺少可用的 API Key，请在服务端环境变量中配置后重启",
        }
        raise HTTPException(
            status_code=422 if availability_reason in {"unknown_model", "disabled"} else 503,
            detail=reasons.get(availability_reason, "所选模型当前不可用"),
        )
    task_id = str(uuid4())
    try:
        task = create_task_document(task_id, owner, payload)
    except ValueError:
        raise HTTPException(
            status_code=503,
            detail="模型配置无效，请检查模型目录及供应商配置",
        ) from None
    try:
        task["prompt_revision"] = active_prompts(database)["revision"]
        database[RESEARCH_COLLECTION].insert_one(task)
    except (OSError, ValueError):
        raise HTTPException(status_code=503, detail="提示词初始化失败，请检查模板来源") from None
    except PyMongoError:
        raise HTTPException(status_code=503, detail="无法保存研究任务，请检查 MongoDB 连接") from None
    try:
        await queue.enqueue(task_id, payload.model_dump(mode="json"))
    except Exception:
        database[RESEARCH_COLLECTION].update_one(
            {"_id": task_id},
            {"$set": {
                "status": "failed",
                "error": "任务队列暂不可用，请检查 Redis 连接",
                "last_error": "queue_unavailable",
                "updated_at": datetime.now(timezone.utc),
            }},
        )
        raise HTTPException(status_code=503, detail="任务队列暂不可用，请检查 Redis 连接") from None
    return ok({"task_id": task_id, "source": "research", "status": "queued"})


@router.get("/tasks/{task_id}")
def get_research_task(
    task_id: UUID,
    owner: str = Depends(get_current_user_id),
    database: Database = Depends(get_mongo_db_sync),
) -> dict:
    task = _read_owned_task(database, task_id, owner)
    decision = _manager_decision(task)
    if decision is not None:
        task["manager_decision"] = decision.model_dump(mode="json")
    return ok({"task_id": str(task_id), **task})


@router.get("/reports")
def list_reports(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 10,
    symbol: Annotated[str | None, Query(pattern=r"^[0-9]{6}$")] = None,
    analysis_date: date | None = None,
    status: Literal["completed", "partial", "failed"] | None = None,
    research_depth: Literal["快速", "基础", "标准", "深度", "全面"] | None = None,
    with_reflection: bool | None = None,
    owner: str = Depends(get_current_user_id),
    database: Database = Depends(get_mongo_db_sync),
) -> dict:
    if not owner:
        raise HTTPException(status_code=401, detail="无法识别当前用户")
    query: dict = {"owner": str(owner)}
    for key, value in (
        ("symbol", symbol),
        ("analysis_date", analysis_date),
        ("status", status),
        ("research_depth", research_depth),
        ("with_reflection", with_reflection),
    ):
        if value is not None:
            query[key] = str(value) if isinstance(value, date) else value
    collection = database[ARCHIVES]
    projection = {
        key: 0
        for key in (
            "owner", "_id", "reports", "turns", "manager_decision", "errors", "error",
            "risk_metrics", "manager_raw_text", "trader_investment_plan",
        )
    }
    try:
        rows = collection.find(query, projection).sort([("created_at", -1), ("_id", -1)])
        return ok({
            "total": collection.count_documents(query),
            "items": list(rows.skip((page - 1) * page_size).limit(page_size)),
        })
    except PyMongoError:
        raise HTTPException(status_code=503, detail="归档查询暂不可用") from None


@router.get("/reports/{task_id}")
def get_report(
    task_id: UUID,
    download: bool = False,
    owner: str = Depends(get_current_user_id),
    database: Database = Depends(get_mongo_db_sync),
):
    if not owner:
        raise HTTPException(status_code=401, detail="无法识别当前用户")
    try:
        row = database[ARCHIVES].find_one(
            {"_id": str(task_id), "owner": str(owner)}, {"_id": 0, "owner": 0}
        )
    except PyMongoError:
        raise HTTPException(status_code=503, detail="归档查询暂不可用") from None
    if not row:
        raise HTTPException(status_code=404, detail="归档不存在")
    if download:
        if not (
            row.get("reports")
            or row.get("manager_decision")
            or row.get("manager_raw_text")
            or row.get("trader_investment_plan")
            or any(turn.get("output_text") for turn in row.get("turns") or [])
        ):
            raise HTTPException(status_code=404, detail="没有可下载的报告")
        return Response(
            content=markdown(row),
            media_type="text/markdown",
            headers=_attachment_headers(f"research-{task_id}.md"),
        )
    return ok(row)


@router.get("/tasks/{task_id}/reports/investment_plan/download", response_class=Response)
def download_research_decision(
    task_id: UUID,
    owner: str = Depends(get_current_user_id),
    database: Database = Depends(get_mongo_db_sync),
) -> Response:
    task = _read_owned_task(database, task_id, owner, {
        "_id": 0, "symbol": 1, "analysis_date": 1, "status": 1,
        "node_status.research_manager": 1, "investment_plan": 1,
        "manager_metrics.validation_warning": 1, "manager_metrics.fallback_attempt": 1,
    })
    decision = _manager_decision(task)
    sections = [f"# {task['symbol']} 研究裁决 · {task['analysis_date']}"]
    if warning := (task.get("manager_metrics") or {}).get("validation_warning"):
        sections.append("> " + warning)
    if decision:
        sections.extend([
            f"研究倾向 {decision.analysis_view} ｜ 置信度 {decision.confidence} ｜ 风险评分 {decision.risk_score}",
            "## 裁决摘要", decision.summary,
            "## 多空分歧与裁决依据", decision.reasoning,
        ])
        for label, items in (
            ("核心证据", decision.core_evidence),
            ("不确定性", decision.uncertainties),
            ("失效条件", decision.invalidation_conditions),
            ("观察事项", decision.watch_items),
        ):
            sections.extend([f"## {label}", "\n".join(f"- {item}" for item in items) or "未提供"])
        sections.extend(["## 风险提示", decision.risk_warning or "未提供"])
    elif raw := manager_fallback(task):
        sections.append(fallback_markdown(raw))
    else:
        raise HTTPException(status_code=409, detail="研究裁决未完成或格式无效")
    sections.append(f"任务 ID {task_id}")
    return Response(
        content="\n\n".join(sections),
        media_type="text/markdown",
        headers=_attachment_headers(f"research-decision-{task_id}.md"),
    )


@router.get("/tasks/{task_id}/reports/final_brief/download", response_class=Response)
def download_final_brief(
    task_id: UUID,
    owner: str = Depends(get_current_user_id),
    database: Database = Depends(get_mongo_db_sync),
) -> Response:
    task = _read_owned_task(database, task_id, owner, {
        "_id": 0, "with_final_brief": 1, "node_status.final_brief": 1,
        "trader_investment_plan": 1, "final_brief_error": 1,
    })
    if not task.get("with_final_brief"):
        raise HTTPException(status_code=409, detail="研究整合员未启用")
    if (task.get("node_status") or {}).get("final_brief") != "completed":
        raise HTTPException(status_code=409, detail=task.get("final_brief_error") or "研究整合员尚未完成")
    report = task.get("trader_investment_plan")
    if not isinstance(report, str) or not report.strip():
        raise HTTPException(status_code=409, detail="最终简报正文为空")
    return Response(
        content=report,
        media_type="text/markdown",
        headers=_attachment_headers(f"final-brief-{task_id}.md"),
    )


@router.get("/tasks/{task_id}/reports/{report_key}/download", response_class=Response)
def download_report(
    task_id: UUID,
    report_key: str,
    owner: str = Depends(get_current_user_id),
    database: Database = Depends(get_mongo_db_sync),
) -> Response:
    mapping = _REPORT_DOWNLOADS.get(report_key)
    if mapping is None:
        raise HTTPException(status_code=404, detail="不支持下载该报告")
    analyst, filename_prefix = mapping
    projection = {"_id": 0, f"reports.{report_key}": 1}
    if analyst:
        projection[f"branch_results.{analyst}.status"] = 1
    task = _read_owned_task(database, task_id, owner, projection)
    report = (task.get("reports") or {}).get(report_key)
    if not isinstance(report, str) or not report.strip():
        raise HTTPException(status_code=409, detail="报告尚未完成或不可用")
    if analyst:
        branch = (task.get("branch_results") or {}).get(analyst) or {}
        if branch and branch.get("status") != "completed":
            raise HTTPException(status_code=409, detail="报告尚未完成或不可用")
    return Response(
        content=report,
        media_type="text/markdown",
        headers=_attachment_headers(f"{filename_prefix}-{task_id}.md"),
    )


@router.get("/tasks/{task_id}/discussion", response_class=Response)
def download_discussion(
    task_id: UUID,
    report_key: Literal["bull_report", "bear_report"],
    owner: str = Depends(get_current_user_id),
    database: Database = Depends(get_mongo_db_sync),
) -> Response:
    task = _read_owned_task(database, task_id, owner, {"_id": 0, f"reports.{report_key}": 1})
    report = (task.get("reports") or {}).get(report_key)
    if not isinstance(report, str) or not report.strip():
        raise HTTPException(status_code=409, detail="该研究员暂无可下载的报告")
    return Response(
        content=report,
        media_type="text/markdown",
        headers=_attachment_headers(f"{report_key.replace('_', '-')}-{task_id}.md"),
    )
