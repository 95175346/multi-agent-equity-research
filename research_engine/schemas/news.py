"""新闻分析师的请求、两阶段取证结果和输出契约。"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import MarketReportAttempt, ToolCallRecord


class NewsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NewsRequest(NewsModel):
    symbol: str = Field(min_length=1, max_length=24)
    requested_date: date


class NewsEvidenceSection(NewsModel):
    """新闻某一取证阶段的原文和状态。"""

    status: Literal["available", "missing", "error"]
    source: str
    data: str | None = Field(default=None, min_length=1)
    reason: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_status(self) -> "NewsEvidenceSection":
        if self.status == "available":
            if not self.data or self.reason is not None:
                raise ValueError("可用新闻证据必须包含原文，且不能同时填写失败原因")
        elif self.data is not None or not self.reason:
            raise ValueError("缺失或错误的新闻证据必须填写原因，且不能包含可用数据")
        return self


class NewsEvidence(NewsModel):
    symbol: str
    requested_date: date
    headlines: NewsEvidenceSection
    details: list[NewsEvidenceSection] = Field(default_factory=list)
    selected_news_ids: list[str] = Field(default_factory=list)


class NewsToolResult(NewsModel):
    evidence: NewsEvidenceSection
    tool_text: str = Field(min_length=1)
    news_ids: list[str] = Field(default_factory=list)


class NewsAnalystOutput(NewsModel):
    report: str = Field(min_length=1)
    evidence: NewsEvidence
    tool_call_records: list[ToolCallRecord] = Field(default_factory=list)
    report_checks: list[str] = Field(default_factory=list)
    report_attempts: list[MarketReportAttempt] = Field(default_factory=list)
