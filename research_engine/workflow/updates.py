"""验证节点交给 LangGraph State 的更新结构。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

from .models import AnalystBranchResult, REPORT_FIELDS


class StateUpdateError(RuntimeError):
    """节点准备的 State 更新不符合研究工作流契约。"""

    def __init__(self, node_id: str, reason: str) -> None:
        super().__init__(f"节点 {node_id} 的 State 更新无效：{reason}")
        self.node_id = node_id


class _MarketNodeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    market_report: str
    tool_call_records: list[dict[str, Any]]
    report_checks: list[str]
    report_attempts: list[dict[str, Any]]
    node_status: dict[str, Literal["completed", "failed"]]
    market_error: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_node_status(self) -> "_MarketNodeUpdate":
        if set(self.node_status) != {"market_analyst"}:
            raise ValueError("node_status 必须且只能包含 market_analyst")
        if self.node_status["market_analyst"] == "completed" and not self.market_report.strip():
            raise ValueError("completed 状态必须有非空 market_report")
        if self.node_status["market_analyst"] == "failed" and self.market_error is None:
            raise ValueError("failed 状态必须包含 market_error")
        return self


class _ResearchBranchUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    market_report: str | None = None
    fundamentals_report: str | None = None
    index_report: str | None = None
    sector_report: str | None = None
    news_report: str | None = None
    chip_report: str | None = None
    valuation_report: str | None = None
    sentiment_report: str | None = None
    branch_results: dict[str, AnalystBranchResult]
    node_status: dict[str, Literal["completed", "failed"]]

    @model_validator(mode="after")
    def validate_branch_shape(self) -> "_ResearchBranchUpdate":
        branch_names = set(self.branch_results)
        if len(branch_names) != 1 or set(self.node_status) != branch_names:
            raise ValueError("一次 State 更新必须只包含一个匹配的分支结果和节点状态")
        (branch_name,) = tuple(branch_names)
        report_field = REPORT_FIELDS.get(branch_name)
        if report_field is None or getattr(self, report_field) is None:
            raise ValueError("分支结果必须对应已注册分析师的报告字段")
        if self.node_status[branch_name] != self.branch_results[branch_name].status:
            raise ValueError("节点状态必须与分支结果状态一致")
        if self.node_status[branch_name] == "completed" and not self.branch_results[branch_name].report.strip():
            raise ValueError("completed 状态必须有非空报告")
        return self


def build_market_node_update(
    *,
    report: str,
    tool_call_records: list[dict[str, Any]],
    report_checks: list[str],
    report_attempts: list[dict[str, Any]],
) -> dict[str, Any]:
    return _validate_market_update({
        "market_report": report,
        "tool_call_records": tool_call_records,
        "report_checks": report_checks,
        "report_attempts": report_attempts,
        "node_status": {"market_analyst": "completed"},
    })


def build_market_failure_update(
    *,
    error: str,
    error_stage: str,
    error_category: str,
    retryable: bool,
    tool_call_records: list[dict[str, Any]] | None = None,
    report_attempts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return _validate_market_update({
        "market_report": "",
        "tool_call_records": tool_call_records or [],
        "report_checks": [],
        "report_attempts": report_attempts or [],
        "node_status": {"market_analyst": "failed"},
        "market_error": {
            "summary": error,
            "error_stage": error_stage,
            "error_category": error_category,
            "retryable": retryable,
        },
    })


def _validate_market_update(update: dict[str, Any]) -> dict[str, Any]:
    try:
        return _MarketNodeUpdate.model_validate(update).model_dump(mode="json")
    except Exception as exc:
        raise StateUpdateError("market_analyst", type(exc).__name__) from exc


def build_research_branch_update(
    name: str,
    branch: AnalystBranchResult,
) -> dict[str, Any]:
    report_field = REPORT_FIELDS.get(name)
    if report_field is None:
        raise StateUpdateError(name, "未注册分支")
    update = {
        report_field: branch.report,
        "branch_results": {name: branch.model_dump(mode="json")},
        "node_status": {name: branch.status},
    }
    try:
        return _ResearchBranchUpdate.model_validate(update).model_dump(
            mode="json", exclude_none=True
        )
    except Exception as exc:
        raise StateUpdateError(name, type(exc).__name__) from exc


def build_research_state_failure_update(
    name: str,
    error: str,
    *,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """为 State 更新自身失败构造最小、有效的分支失败结果。"""

    if name not in REPORT_FIELDS:
        raise StateUpdateError(name, "未注册分支")
    failure = AnalystBranchResult(
        status="failed",
        error=error,
        node_id=name,
        agent_id=agent_id or f"research_{name.removesuffix('_analyst')}_analyst",
        error_stage="state_update",
        error_category="state_update_error",
        retryable=False,
    )
    update = {
        REPORT_FIELDS[name]: "",
        "branch_results": {name: failure.model_dump(mode="json")},
        "node_status": {name: "failed"},
    }
    return _ResearchBranchUpdate.model_validate(update).model_dump(
        mode="json", exclude_none=True
    )
