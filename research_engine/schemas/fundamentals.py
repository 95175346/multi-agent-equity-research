"""研究版基本面分析师的输入、证据和输出结构。"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import MarketReportAttempt, ToolCallRecord


class FundamentalsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FundamentalsRequest(FundamentalsModel):
    symbol: str = Field(pattern=r"^[0-9]{6}$")
    requested_date: date


class CompanyProfile(FundamentalsModel):
    name: str | None = None
    industry: str | None = None
    board: str | None = None
    area: str | None = None
    listed_on: date | None = None


class FundamentalMetric(FundamentalsModel):
    value: Annotated[float, Field(strict=True, allow_inf_nan=False)]
    unit: Literal["percent", "ratio", "multiple", "currency", "currency_per_share", "days", "shares"]
    basis: Literal[
        "report_snapshot", "year_to_date", "single_quarter", "trailing_twelve_months",
        "daily_snapshot", "historical_percentile", "peer_snapshot",
    ]
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    period_end: date | None = None
    published_on: date | None = None
    actual_data_date: date | None = None
    observed_on: date | None = None
    sample_count: int | None = Field(default=None, ge=1)
    window_start: date | None = None

    @model_validator(mode="after")
    def validate_metric(self) -> FundamentalMetric:
        if (self.currency is not None) != (self.unit in {"currency", "currency_per_share"}):
            raise ValueError("金额或每股金额必须标记币种，其他单位不使用币种")
        if self.period_end and self.published_on and self.published_on < self.period_end:
            raise ValueError("披露日不能早于报告期末日")
        if self.period_end and self.observed_on and self.observed_on < self.period_end:
            raise ValueError("快照入库日期不能早于报告期末日")
        return self


EvidenceT = TypeVar("EvidenceT")


class EvidenceSection(FundamentalsModel, Generic[EvidenceT]):
    status: Literal["available", "missing", "error", "not_attempted"]
    source: str | None = Field(default=None, min_length=1)
    data: EvidenceT | None = None
    reason: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_status(self) -> EvidenceSection[EvidenceT]:
        if self.status == "available":
            if not self.source or not self.data:
                raise ValueError("可用证据必须包含数据和来源")
        elif self.data is not None or not self.reason:
            raise ValueError("不可用证据必须说明原因，且不能带数据")
        return self


class PeerValuation(FundamentalsModel):
    industry: str = Field(min_length=1)
    industry_medians: dict[str, FundamentalMetric] = Field(default_factory=dict)
    by_symbol: dict[str, dict[str, FundamentalMetric]] = Field(default_factory=dict)


class FundamentalsEvidence(FundamentalsRequest):
    valuation_cutoff_date: date | None = None
    company: EvidenceSection[CompanyProfile]
    financial_snapshot: EvidenceSection[dict[str, FundamentalMetric]]
    quarterly_statement: EvidenceSection[dict[str, tuple[FundamentalMetric, ...]]]
    cash_flow: EvidenceSection[dict[str, tuple[FundamentalMetric, ...]]]
    valuation_snapshot: EvidenceSection[dict[str, FundamentalMetric]]
    historical_valuation: EvidenceSection[dict[str, FundamentalMetric]]
    peer_comparison: EvidenceSection[PeerValuation]

    @model_validator(mode="after")
    def validate_evidence_dates(self) -> FundamentalsEvidence:
        cutoff = self.valuation_cutoff_date or self.requested_date
        if cutoff > self.requested_date:
            raise ValueError("估值查询截止日不能晚于请求日")

        financial_metrics = list((self.financial_snapshot.data or {}).values())
        for section in (self.quarterly_statement, self.cash_flow):
            for series in (section.data or {}).values():
                financial_metrics.extend(series)

        valuation_metrics = list((self.valuation_snapshot.data or {}).values())
        valuation_metrics.extend((self.historical_valuation.data or {}).values())
        if self.peer_comparison.data:
            valuation_metrics.extend(self.peer_comparison.data.industry_medians.values())
            for metrics in self.peer_comparison.data.by_symbol.values():
                valuation_metrics.extend(metrics.values())

        for metric in (*financial_metrics, *valuation_metrics):
            dates = (metric.period_end, metric.published_on, metric.actual_data_date, metric.observed_on)
            if any(day is not None and day > self.requested_date for day in dates):
                raise ValueError("证据日期不能晚于请求日")
        for metric in valuation_metrics:
            if metric.actual_data_date and metric.actual_data_date > cutoff:
                raise ValueError("估值实际数据日不能晚于查询截止日")
        return self


class FundamentalsAnalystOutput(FundamentalsModel):
    fundamentals_report: str = Field(min_length=1)
    evidence: FundamentalsEvidence
    tool_call_records: list[ToolCallRecord] = Field(default_factory=list)
    report_checks: list[str] = Field(default_factory=list)
    report_attempts: list[MarketReportAttempt] = Field(default_factory=list)
