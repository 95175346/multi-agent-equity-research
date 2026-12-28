"""将研究图任务保存到研究专属集合。"""

from datetime import datetime, timezone
from uuid import uuid4

from pymongo.database import Database
from research_engine.prompts.registry import active as active_prompts, use_release

from ..model_catalog import (
    load_model_catalog,
    resolve_role_models,
    resolved_role_parameters,
)
from ..settings import config_version_for, get_settings
from ..workflow.engine import ResearchWorkflowEngine
from ..workflow.models import ResearchRequest, ResearchResult


RESEARCH_COLLECTION = "research_tasks"


def run_research_task(
    database: Database, engine: ResearchWorkflowEngine, request: ResearchRequest
) -> ResearchResult:
    collection = database[RESEARCH_COLLECTION]
    task_id = str(uuid4())
    now = datetime.now(timezone.utc)
    settings = get_settings()
    catalog = load_model_catalog(settings.MODEL_CONFIG_PATH)
    version = config_version_for(settings, catalog)
    resolved_models = resolve_role_models(catalog)
    revision = active_prompts(database)["revision"]
    collection.insert_one({
        "prompt_revision": revision,
        "_id": task_id, "source": "research", "kind": "parallel_research", "status": "running",
        "config_version": version, "resolved_models": resolved_models,
        "model_settings": {
            "resolved_models": resolved_models,
            "resolved_model_parameters": resolved_role_parameters(catalog, resolved_models),
            "config_version": version,
            "mode": "demo" if settings.RESEARCH_DEMO_MODE else "live",
        },
        "request": request.model_dump(mode="json"), "reports": {}, "branch_results": {},
        "node_status": {}, "trader_investment_plan": "",
        "final_brief_metrics": None, "final_brief_error": None,
        "created_at": now, "updated_at": now,
    })

    def save_progress(statuses: dict[str, str]) -> None:
        collection.update_one({"_id": task_id}, {"$set": {
            "node_status": statuses, "updated_at": datetime.now(timezone.utc),
        }})

    try:
        with use_release(database, revision):
            result = engine.run(request, task_id=task_id, on_progress=save_progress)
        collection.update_one({"_id": task_id}, {"$set": {
            **result.model_dump(mode="json"), "updated_at": datetime.now(timezone.utc),
        }})
    except Exception:
        # 在任务层记录图执行或结果保存失败，分支失败由各分析师节点记录。
        collection.update_one({"_id": task_id}, {"$set": {
            "status": "failed", "error": "研究图执行或结果保存失败，请查看日志",
            "updated_at": datetime.now(timezone.utc),
        }})
        raise
    return result
