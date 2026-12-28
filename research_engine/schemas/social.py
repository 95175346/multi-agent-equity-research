"""社交媒体分析师的请求、取证结果与报告输出契约。"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import MarketReportAttempt, ToolCallRecord


class SocialModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SocialRequest(SocialModel):
    symbol: str = Field(min_length=1, max_length=24)
    requested_date: date


class SocialEvidence(SocialModel):
    symbol: str
    requested_date: date
    status: Literal["available", "missing", "error"]
    source: str
    data: str | None = Field(default=None, min_length=1)
    reason: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_status(self) -> "SocialEvidence":
        if self.status == "available":
            if not self.data or self.reason is not None:
                raise ValueError("可用社交情绪证据必须包含原文，且不能同时填写失败原因")
        elif self.data is not None or not self.reason:
            raise ValueError("缺失或错误的社交情绪证据必须说明原因，且不能包含可用数据")
        return self


class SocialToolResult(SocialModel):
    evidence: SocialEvidence
    tool_text: str = Field(min_length=1)


class SocialAnalystOutput(SocialModel):
    report: str = Field(min_length=1)
    evidence: SocialEvidence
    tool_call_records: list[ToolCallRecord] = Field(default_factory=list)
    report_checks: list[str] = Field(default_factory=list)
    report_attempts: list[MarketReportAttempt] = Field(default_factory=list)
