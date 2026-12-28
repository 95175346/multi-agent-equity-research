"""按任务归档可独立阅读的报告。python -m research_engine.persistence.reports 补录历史。"""
from collections import Counter
from uuid import UUID

from .research_tasks import RESEARCH_COLLECTION
from ..schemas.research_manager import ResearchManagerOutput

ARCHIVES = "research_report_archives"
LABELS = {
    "market_report": "市场", "fundamentals_report": "基本面", "index_report": "大盘",
    "chip_report": "筹码", "valuation_report": "估值",
    "sector_report": "板块", "news_report": "新闻", "sentiment_report": "情绪",
    "risk_assessment": "风险评估",
    "bull_report": "乐观研究员", "bear_report": "审慎研究员",
}
RISK_LABELS = {"risky_opinion": "高弹性", "safe_opinion": "防御", "neutral_opinion": "基准"}


def _delivered_plan(task: dict) -> str:
    if (task.get("status") not in {"completed", "partial"}
            or (task.get("node_status") or {}).get("research_manager") != "completed"
            or not isinstance(task.get("investment_plan"), str)):
        return ""
    return task["investment_plan"]


def manager_fallback(task: dict) -> str:
    metrics = task.get("manager_metrics") or {}
    if metrics.get("fallback_attempt") and metrics.get("validation_warning"):
        return _delivered_plan(task)
    return ""


def fallback_markdown(text: str) -> str:
    # 用缩进按纯文本导出，包括回复中可能存在的未闭合代码围栏。
    return "## 研究裁决材料（待核实）\n\n    " + text.replace("\n", "\n    ")


def manager_decision(task: dict) -> ResearchManagerOutput | None:
    plan = _delivered_plan(task)
    if not plan or (task.get("manager_metrics") or {}).get("fallback_attempt"):
        return None
    try:
        return ResearchManagerOutput.model_validate_json(plan)
    except ValueError:
        return None


def snapshot(task):
    task_id = task.get("task_id")
    if (not task.get("owner") or task.get("kind") != "parallel_research"
            or task.get("source") != "research" or task.get("_id") != task_id
            or task.get("status") not in {"completed", "partial", "failed"}):
        return None
    try:
        UUID(str(task_id))
    except ValueError:
        return None
    row = {k: task.get(k) for k in (
        "owner", "task_id", "symbol", "analysis_date", "model", "research_depth",
        "with_researchers", "with_manager", "with_reflection", "enabled_analysts",
        "with_risk", "with_final_brief", "risk_self_debate", "risk_assessment_status",
        "risk_assessment_error", "risk_assessment_metrics", "final_trade_decision",
        "trader_investment_plan", "final_brief_metrics", "final_brief_error",
        "created_at", "updated_at", "status", "node_status", "errors", "error",
        "bull_prompt_snapshot_id", "bear_prompt_snapshot_id",
        "config_version", "model_settings", "prompt_revision",
    )}
    reports = {k: v for k, v in (task.get("reports") or {}).items()
               if (k in LABELS or k in RISK_LABELS) and isinstance(v, str) and v.strip()}
    debate = task.get("investment_debate_state") or {}
    decision = manager_decision(task)
    fallback = manager_fallback(task)
    metrics = task.get("manager_metrics") or {}
    attempts = [a for b in (task.get("branch_results") or {}).values()
                for a in b.get("report_attempts", [])]
    # 首轮沿用原有独立字段，后续轮次从讨论历史取，避免首轮重复计费。
    researcher_attempts = [task[k] for k in ("bull_model_attempt", "bear_model_attempt") if task.get(k)]
    researcher_attempts.extend(
        turn["model_attempt"] for turn in debate.get("turn_history", [])
        if turn.get("round_number", 1) > 1 and turn.get("model_attempt")
    )
    for attempt in researcher_attempts:
        attempts.extend(attempt.get("retry_history") or [])
        attempts.append(attempt)
    attempts.extend(metrics.get("attempts") or [])
    assessment_attempts = (task.get("risk_assessment_metrics") or {}).get("attempts")
    if isinstance(assessment_attempts, list):
        attempts.extend(assessment_attempts)
    final_brief_attempt = (task.get("final_brief_metrics") or {}).get("model_attempt")
    if isinstance(final_brief_attempt, dict):
        attempts.extend(final_brief_attempt.get("retry_history") or [])
        attempts.append(final_brief_attempt)
    risk = task.get("risk_metrics")
    if risk:
        row.update(risk_mode=risk["mode"], risk_metrics=risk)
        for turn in risk["turns"]:
            if attempt := turn.get("model_attempt"):
                attempts.extend(attempt.get("retry_history") or [])
                attempts.append(attempt)
    tokens = [(a.get("token_usage") or {}).get("total_tokens") for a in attempts]
    known = [x for x in tokens if isinstance(x, int)]
    elapsed = None
    if row["updated_at"] and row["created_at"]:
        elapsed = (row["updated_at"] - row["created_at"]).total_seconds()
    row.update(_id=task_id, reports=reports, report_count=len(reports),
               turns=[{k: turn.get(k) for k in ("speaker", "round_number", "status", "output_text")}
                      for turn in debate.get("turn_history", [])],
               rounds=debate.get("completed_rounds"), duration_seconds=elapsed,
               recorded_tokens=sum(known) if known else None, recorded_attempts=len(attempts) or None,
               manager_revision=metrics.get("prompt_revision"),
               manager_warning=metrics.get("validation_warning") if decision or fallback else None,
               manager_raw_text=fallback or None,
               manager_decision=decision.model_dump() if decision else None,
               view=decision.analysis_view if decision else None)
    return row


def archive(db, task):
    row = snapshot(task)
    if not row:
        return "skipped"
    result = db[ARCHIVES].update_one({"_id": row["_id"], "owner": row["owner"]},
                                     {"$setOnInsert": row}, upsert=True)
    return "created" if result.upserted_id else "existing"


def backfill(db):
    from .indexes import ensure_indexes

    ensure_indexes(db)
    return Counter(archive(db, task) for task in db[RESEARCH_COLLECTION].find(
        {"kind": "parallel_research", "status": {"$in": ["completed", "partial", "failed"]}}))


def markdown(row):
    lines = [f"# {row['symbol']} · {row['analysis_date']} 研究报告",
             f"任务 {row['task_id']} · {row['status']} · {row['model']}"]
    for key, title in LABELS.items():
        if key in row["reports"]:
            lines.extend(["## " + title, row["reports"][key]])
    for turn in row["turns"]:
        lines.extend([f"## 第 {turn['round_number']} 轮 · {turn['speaker']} · {turn['status']}",
                      turn["output_text"] or "未生成有效发言"])
    if row.get("manager_raw_text"):
        lines.extend(["> " + row["manager_warning"], fallback_markdown(row["manager_raw_text"])])
    elif row["manager_decision"]:
        import json
        if row.get("manager_warning"):
            lines.append("> " + row["manager_warning"])
        lines.extend(["## 研究裁决", "~~~json\n" + json.dumps(
            row["manager_decision"], ensure_ascii=False, indent=2) + "\n~~~"])
    risk = row.get("risk_metrics")
    if risk:
        serial = risk["mode"] == "serial"
        mode = "三方串行讨论" if serial else "单节点自我辩论"
        lines.append(f"## 风险研究 · {mode} · {risk['status']}")
        if risk.get("error"):
            lines.append(risk["error"])
        if serial:
            for turn in risk["turns"]:
                label = RISK_LABELS[turn["node"].removesuffix("_analyst") + "_opinion"]
                lines.extend([f"### 第 {turn['round']} 轮 · {label}",
                              turn.get("output_text") or turn.get("error") or "未生成有效发言"])
        else:
            for key, label in RISK_LABELS.items():
                if key in row["reports"]:
                    lines.extend([f"### {label}情景观点", row["reports"][key]])
        for turn in risk["turns"]:
            attempt = turn.get("model_attempt") or {}
            for previous in attempt.get("retry_history") or []:
                lines.extend(f"重试前诊断 · {issue}" for issue in previous.get("issues", []))
            lines.extend(attempt.get("issues", []))
    if (row.get("with_final_brief") or row.get("trader_investment_plan")
            or row.get("final_brief_error")):
        brief = row.get("trader_investment_plan")
        status = (row.get("node_status") or {}).get("final_brief") or "missing"
        lines.append("## 研究整合员简报")
        if isinstance(brief, str) and brief.strip() and status in {"completed", "missing"}:
            lines.append(brief)
        else:
            lines.append(f"状态：{status}")
            if row.get("final_brief_error"):
                lines.append(f"错误：{row['final_brief_error']}")
    return "\n\n".join(lines)


if __name__ == "__main__":
    from ..settings import get_settings
    from pymongo import MongoClient

    settings = get_settings()
    with MongoClient(settings.MONGO_URI) as client:
        print(backfill(client[settings.MONGO_DB]))
