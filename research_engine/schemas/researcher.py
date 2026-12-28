"""研究版研究员角色的首轮输入与输出契约。"""

from __future__ import annotations

from datetime import date
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..debate.state import DebateParticipantResult
from ..reports.evidence_checks import EvidenceChecks
from .common import MarketReportAttempt


ResearchReportField = Literal[
    "market_report",
    "fundamentals_report",
    "news_report",
    "sentiment_report",
    "index_report",
    "sector_report",
    "chip_report",
    "valuation_report",
]

CORE_REPORT_ORDER: tuple[ResearchReportField, ...] = (
    "market_report",
    "fundamentals_report",
    "news_report",
    "sentiment_report",
    "index_report",
    "sector_report",
)
RESEARCH_REPORT_ORDER = (*CORE_REPORT_ORDER, "chip_report", "valuation_report")


class ResearcherOpeningInput(BaseModel):
    """多空研究员并行首轮共用的只读报告输入。

    首轮双方并行且不看对方发言；后续轮次读取已完成历史和对方最新发言。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str = Field(min_length=1)
    symbol: str = Field(min_length=1)
    analysis_date: str = Field(min_length=10)
    company_name: str = Field(min_length=1)
    market_name: str = "中国A股"
    currency_name: str = "人民币"
    currency_symbol: str = "¥"
    reports: dict[ResearchReportField, str]
    checks: EvidenceChecks = Field(default_factory=EvidenceChecks)
    round_number: int = Field(default=1, ge=1)
    historical_context: str = ""
    opponent_latest_report: str = ""
    past_lessons: str = ""

    @field_validator("symbol")
    @classmethod
    def require_a_share_symbol(cls, value: str) -> str:
        if not re.fullmatch(r"\d{6}", value):
            raise ValueError("研究员当前只接受六位 A 股代码")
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

    @field_validator("reports")
    @classmethod
    def require_nonempty_report_material(
        cls,
        value: dict[ResearchReportField, str],
    ) -> dict[ResearchReportField, str]:
        normalized = {
            key: report.strip()
            for key, report in value.items()
            if isinstance(report, str) and report.strip()
        }
        if not normalized:
            raise ValueError("研究员至少需要一份成功的上游报告")
        return {key: normalized[key] for key in RESEARCH_REPORT_ORDER if key in normalized}

    @model_validator(mode="after")
    def validate_round_context(self) -> "ResearcherOpeningInput":
        if self.round_number == 1 and (
            self.historical_context or self.opponent_latest_report
        ):
            raise ValueError("首轮并行开局的讨论历史和对方报告必须为空")
        if self.round_number > 1 and not self.historical_context:
            raise ValueError("后续轮次必须提供此前讨论历史")
        if self.round_number > 1 and not self.opponent_latest_report:
            raise ValueError("后续轮次必须提供对方最近一次发言")
        return self


class BullResearcherInput(ResearcherOpeningInput):
    """乐观研究员的首轮输入契约。"""


class BullResearcherOutput(BaseModel):
    """乐观研究员写回的个人报告和单次发言记录。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    bull_report: str = Field(min_length=1)
    turn: DebateParticipantResult
    prompt_snapshot_id: str
    model_attempt: MarketReportAttempt


class BearResearcherInput(ResearcherOpeningInput):
    """审慎研究员的首轮输入契约。"""


class BearResearcherOutput(BaseModel):
    """审慎研究员写回的个人报告和单次发言记录。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    bear_report: str = Field(min_length=1)
    turn: DebateParticipantResult
    prompt_snapshot_id: str
    model_attempt: MarketReportAttempt
