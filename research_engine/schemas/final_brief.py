"""研究整合员的输入输出契约。"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .common import MarketReportAttempt


ReportAvailability = Literal["available", "disabled", "failed", "empty", "missing"]
RiskAssessmentStatus = Literal["pending", "passed", "failed", "not_enabled"]


class FinalBriefInput(BaseModel):
    """把本次任务的研究结论、风险结果和阶段材料交给整合员。"""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    task_id: str = Field(min_length=1)
    symbol: str = Field(pattern=r"^\d{6}$")
    analysis_date: str
    investment_plan: str = Field(min_length=1)
    risk_assessment: str = ""
    risk_assessment_status: RiskAssessmentStatus = "not_enabled"
    risk_assessment_error: str | None = None
    final_trade_decision: dict[str, Any] | None = None
    metric_scope: str = ""
    analyst_reports: dict[str, str] = Field(default_factory=dict)
    research_reports: dict[str, str] = Field(default_factory=dict)
    risk_reports: dict[str, str] = Field(default_factory=dict)
    report_status: dict[str, ReportAvailability] = Field(default_factory=dict)

    @field_validator("task_id")
    @classmethod
    def require_nonblank_task_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("task_id 不能为空")
        return value

    @field_validator("analysis_date")
    @classmethod
    def require_iso_date(cls, value: str) -> str:
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("analysis_date 必须使用 YYYY-MM-DD 格式") from exc
        if parsed.isoformat() != value:
            raise ValueError("analysis_date 必须使用 YYYY-MM-DD 格式")
        return value

    @field_validator("investment_plan")
    @classmethod
    def require_nonblank_investment_plan(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("investment_plan 不能为空")
        return value.strip()


class FinalBriefOutput(BaseModel):
    """整合员生成的用户版简报及可追踪的调用信息。"""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    task_id: str = Field(min_length=1)
    trader_investment_plan: str = Field(min_length=1)
    prompt_snapshot_id: str = Field(min_length=1)
    model_attempt: MarketReportAttempt
    metric_scope_repaired: bool = False

    @field_validator("trader_investment_plan")
    @classmethod
    def require_nonblank_report(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("用户版研究简报不能为空")
        return value.strip()
