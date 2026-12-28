"""研究整合员节点，把工作流 State 交给独立整合员并写回最终简报。"""

from __future__ import annotations

from collections.abc import Callable
from time import perf_counter
from typing import Any

from ..agents.final_brief import FinalBriefAgent
from ..reports.metric_scope import build_metric_scope
from .models import REPORT_FIELDS
from ..schemas.final_brief import FinalBriefInput, FinalBriefOutput
from .state import ResearchWorkflowState


def _report_status(state: ResearchWorkflowState) -> dict[str, str]:
    statuses: dict[str, str] = {}
    enabled = set(state["enabled_analysts"])
    branches = state.get("branch_results") or {}
    for analyst, field in REPORT_FIELDS.items():
        if analyst not in enabled:
            statuses[field] = "disabled"
            continue
        branch = branches.get(analyst)
        if not branch:
            statuses[field] = "missing"
        elif branch.get("status") == "failed":
            statuses[field] = "failed"
        elif not str(branch.get("report") or state.get(field) or "").strip():
            statuses[field] = "empty"
        else:
            statuses[field] = "available"
    return statuses


def build_final_brief_input(state: ResearchWorkflowState) -> FinalBriefInput:
    """按阶段边界把 State 整理为整合员的固定输入契约。"""

    statuses = _report_status(state)
    branches = state.get("branch_results") or {}
    analyst_reports = {}
    for analyst, field in REPORT_FIELDS.items():
        if statuses.get(field) != "available":
            continue
        branch_report = str((branches.get(analyst) or {}).get("report") or "")
        analyst_reports[field] = branch_report or str(state.get(field) or "")
    research_reports = {
        name: str(state.get(name) or "")
        for name in ("bull_report", "bear_report")
        if str(state.get(name) or "").strip()
    }
    risk_reports = {
        name: str(state.get(name) or "")
        for name in ("risky_opinion", "safe_opinion", "neutral_opinion", "risk_assessment")
        if str(state.get(name) or "").strip()
    }
    risk_error = state.get("risk_assessment_error")
    risk_metrics = state.get("risk_metrics") or {}
    if not risk_error and risk_metrics.get("status") == "blocked":
        risk_error = risk_metrics.get("error")
    return FinalBriefInput(
        task_id=state["task_id"],
        symbol=state["symbol"],
        analysis_date=state["analysis_date"],
        investment_plan=state["investment_plan"],
        risk_assessment=state.get("risk_assessment", ""),
        risk_assessment_status=state.get("risk_assessment_status", "not_enabled"),
        risk_assessment_error=risk_error,
        final_trade_decision=state.get("final_trade_decision"),
        metric_scope=build_metric_scope(state.get("branch_results")),
        analyst_reports=analyst_reports,
        research_reports=research_reports,
        risk_reports=risk_reports,
        report_status=statuses,
    )


def make_final_brief_node(agent: Callable) -> Callable:
    """创建只负责整合员 State 交接的节点函数。"""

    def finalize(state: ResearchWorkflowState) -> dict[str, Any]:
        started = perf_counter()
        try:
            request = build_final_brief_input(state)
            output = FinalBriefOutput.model_validate(agent(request))
            if output.task_id != state["task_id"]:
                raise ValueError("整合员结果与当前任务不匹配")
        except Exception as exc:
            return {
                "node_status": {"final_brief": "failed"},
                "final_brief_error": type(exc).__name__,
                "final_brief_metrics": {
                    "duration_ms": round((perf_counter() - started) * 1000),
                    "error": type(exc).__name__,
                },
            }

        return {
            "trader_investment_plan": output.trader_investment_plan,
            "final_brief_error": None,
            "final_brief_metrics": {
                "prompt_snapshot_id": output.prompt_snapshot_id,
                "model_attempt": output.model_attempt.model_dump(mode="json"),
                "metric_scope_repaired": output.metric_scope_repaired,
                "duration_ms": round((perf_counter() - started) * 1000),
            },
            "node_status": {"final_brief": "completed"},
        }

    return finalize
