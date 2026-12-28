"""大盘环境研究的请求、原版综合取数证据与 Agent 输出契约。"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import MarketReportAttempt, ToolCallRecord


class IndexEnvironmentModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class IndexEnvironmentRequest(IndexEnvironmentModel):
    """大盘研究只需要分析日期，不需要个股代码。"""

    requested_date: date
    lookback_days: int = Field(default=60, ge=5, le=365)


class IndexEvidenceSection(IndexEnvironmentModel):
    """单个大盘数据维度的取数结果，保留“无数据”和“取数出错”的区别。"""

    status: Literal["available", "missing", "error", "not_attempted"]
    source: str | None = Field(default=None, min_length=1)
    actual_data_date: date | None = None
    data: str | None = Field(default=None, min_length=1)
    reason: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_status(self) -> IndexEvidenceSection:
        if self.status == "available":
            if not self.source or not self.data:
                raise ValueError("可用的大盘证据必须包含来源和非空数据")
            if self.reason is not None:
                raise ValueError("可用的大盘证据不能同时填写缺失或错误原因")
        elif self.data is not None or not self.reason:
            raise ValueError("缺失、错误或未尝试的大盘证据必须说明原因，且不能包含数据")
        return self


class IndexEnvironmentEvidence(IndexEnvironmentModel):
    """大盘综合取数原文及可从原文单独识别的维度证据。"""

    requested_date: date
    aggregate_report: IndexEvidenceSection
    china_market_overview: IndexEvidenceSection
    index_trend: IndexEvidenceSection
    market_overview: IndexEvidenceSection
    market_breadth: IndexEvidenceSection
    market_environment: IndexEvidenceSection
    market_cycle: IndexEvidenceSection
    northbound_flow: IndexEvidenceSection
    margin_trading: IndexEvidenceSection
    limit_statistics: IndexEvidenceSection
    index_technical: IndexEvidenceSection

    @model_validator(mode="after")
    def validate_actual_dates(self) -> IndexEnvironmentEvidence:
        for section_name in (
            "aggregate_report", "china_market_overview", "index_trend", "market_overview", "market_breadth", "market_environment",
            "market_cycle", "northbound_flow", "margin_trading", "limit_statistics",
            "index_technical",
        ):
            section = getattr(self, section_name)
            if section.actual_data_date and section.actual_data_date > self.requested_date:
                raise ValueError(f"{section_name} 的实际数据日期晚于请求日期")
        return self


class IndexEnvironmentAnalystOutput(IndexEnvironmentModel):
    """大盘 Agent 的节点输出：报告和它实际依据的证据一并返回。"""

    report: str = Field(min_length=1)
    evidence: IndexEnvironmentEvidence
    tool_call_records: list[ToolCallRecord] = Field(default_factory=list)
    report_attempts: list[MarketReportAttempt] = Field(default_factory=list)
