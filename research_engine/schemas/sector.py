"""板块分析师的输入、综合取数证据和输出契约。"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import MarketReportAttempt, ToolCallRecord


class SectorModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SectorRequest(SectorModel):
    symbol: str = Field(min_length=1, max_length=24)
    requested_date: date


class SectorEvidenceSection(SectorModel):
    """一个板块证据维度的状态及其来源文本。"""

    status: Literal["available", "missing", "error", "not_attempted"]
    source: str
    actual_data_date: date | None = None
    data: str | None = Field(default=None, min_length=1)
    reason: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_status(self) -> "SectorEvidenceSection":
        if self.status == "available":
            if not self.data or self.reason is not None:
                raise ValueError("可用板块证据必须包含数据文本，且不能同时填写失败原因")
        elif self.data is not None or not self.reason:
            raise ValueError("缺失或错误的板块证据必须填写原因，且不能包含可用数据")
        return self


class SectorEvidence(SectorModel):
    symbol: str
    requested_date: date
    aggregate_report: SectorEvidenceSection
    sector_performance: SectorEvidenceSection
    sector_fund_flow: SectorEvidenceSection
    peer_comparison: SectorEvidenceSection

    @model_validator(mode="after")
    def validate_dates(self) -> "SectorEvidence":
        for section in (self.aggregate_report, self.sector_performance, self.sector_fund_flow, self.peer_comparison):
            if section.actual_data_date and section.actual_data_date > self.requested_date:
                raise ValueError("板块工具实际数据日期晚于请求日期")
        return self


class SectorAnalystOutput(SectorModel):
    report: str = Field(min_length=1)
    evidence: SectorEvidence
    tool_call_records: list[ToolCallRecord] = Field(default_factory=list)
    report_checks: list[str] = Field(default_factory=list)
    report_attempts: list[MarketReportAttempt] = Field(default_factory=list)
