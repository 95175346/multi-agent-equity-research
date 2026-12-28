"""工作流请求与任务结束后的结果结构。"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..schemas.common import MarketReportAttempt, ToolCallRecord
from ..debate.state import DebateParticipantResult, DebateState, ResearchDepth
from ..risk.state import RiskDebateState


AnalystName = Literal[
    "market_analyst", "fundamentals_analyst", "index_analyst", "sector_analyst", "news_analyst", "social_analyst",
    "chip_analyst", "valuation_analyst",
]
# 所有已接入的角色；新增角色先进入可选范围，不会自动改变默认组合。
CORE_ANALYST_NAMES: tuple[AnalystName, ...] = (
    "market_analyst", "fundamentals_analyst", "index_analyst", "sector_analyst", "news_analyst", "social_analyst",
)
EXTENSION_ANALYST_NAMES = ("chip_analyst", "valuation_analyst")
SUPPORTED_ANALYST_NAMES = (*CORE_ANALYST_NAMES, *EXTENSION_ANALYST_NAMES)
ANALYST_NAMES: tuple[AnalystName, ...] = ("market_analyst", "fundamentals_analyst")
REPORT_FIELDS = {
    "market_analyst": "market_report",
    "fundamentals_analyst": "fundamentals_report",
    "index_analyst": "index_report",
    "sector_analyst": "sector_report",
    "news_analyst": "news_report",
    "chip_analyst": "chip_report",
    "valuation_analyst": "valuation_report",
    "social_analyst": "sentiment_report",
}


class MarketResearchRequest(BaseModel):
    """独立研究入口的最小请求。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    symbol: str = Field(min_length=1, max_length=24)
    analysis_date: str

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        return value.upper()

    @field_validator("symbol")
    @classmethod
    def validate_symbol_characters(cls, value: str) -> str:
        allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_^/")
        if any(character not in allowed for character in value):
            raise ValueError("symbol 只能包含字母、数字、点、短横线、下划线、插入符或斜线")
        return value

    @field_validator("analysis_date")
    @classmethod
    def validate_analysis_date(cls, value: str) -> str:
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("analysis_date 必须使用 YYYY-MM-DD 格式") from exc
        return parsed.isoformat()


class MarketAnalystInput(BaseModel):
    """从工作流 State 传给市场 Agent 的确定输入契约。"""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    source: str
    symbol: str
    analysis_date: str
    company_name: str
    market_name: str
    currency_symbol: str


class MarketResearchResult(BaseModel):
    """第一阶段图执行后返回给调用方的结果。"""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    source: str = "research"
    status: str
    symbol: str
    analysis_date: str
    reports: dict[str, str]
    tool_call_records: list[dict[str, Any]]
    node_status: dict[str, str]
    model_settings: dict[str, Any] = Field(default_factory=dict)
    report_checks: list[str] = Field(default_factory=list)
    report_attempts: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
    error_detail: dict[str, Any] | None = None


class ResearchRequest(MarketResearchRequest):
    enabled_analysts: tuple[AnalystName, ...] = Field(default=ANALYST_NAMES, min_length=1)
    research_depth: ResearchDepth = "标准"
    risk_self_debate: bool | None = None

    @field_validator("symbol")
    @classmethod
    def require_a_share(cls, value: str) -> str:
        if len(value) != 6 or not value.isascii() or not value.isdigit():
            raise ValueError("当前并行研究图只支持六位 A 股股票代码")
        return value

    @field_validator("enabled_analysts")
    @classmethod
    def require_unique_analysts(cls, value: tuple[AnalystName, ...]) -> tuple[AnalystName, ...]:
        if len(set(value)) != len(value):
            raise ValueError("不能重复启用同一个分析师")
        return tuple(name for name in SUPPORTED_ANALYST_NAMES if name in value)


class AnalystBranchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["completed", "failed"]
    report: str = ""
    evidence: dict[str, Any] | None = None
    tool_call_records: list[ToolCallRecord] = Field(default_factory=list)
    report_checks: list[str] = Field(default_factory=list)
    report_attempts: list[MarketReportAttempt] = Field(default_factory=list)
    error: str | None = None
    node_id: str | None = None
    agent_id: str | None = None
    error_stage: str | None = None
    error_category: str | None = None
    retryable: bool = False


class ResearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    source: Literal["research"] = "research"
    status: Literal["completed", "partial", "failed"]
    symbol: str
    analysis_date: str
    enabled_analysts: tuple[AnalystName, ...]
    reports: dict[str, str]
    branch_results: dict[str, AnalystBranchResult]
    node_status: dict[str, str]
    errors: dict[str, str] = Field(default_factory=dict)
    model_settings: dict[str, Any] = Field(default_factory=dict)


class OpeningResearchResult(ResearchResult):
    """仅在启用首轮时返回双方发言，保留原有纯分析师任务的输出结构。"""

    bull_turn: DebateParticipantResult | None
    bear_turn: DebateParticipantResult | None
    bull_prompt_snapshot_id: str | None
    bear_prompt_snapshot_id: str | None
    bull_model_attempt: MarketReportAttempt | None
    bear_model_attempt: MarketReportAttempt | None
    investment_debate_state: DebateState | None = None


class JudgedDebateState(DebateState):
    """只扩展经理成功后的讨论快照，第二阶段的字段及校验保持不变。"""

    judge_decision: str
    current_response: str


class ManagedResearchResult(OpeningResearchResult):
    investment_debate_state: JudgedDebateState | DebateState | None = None
    investment_plan: str
    manager_metrics: dict[str, Any]


class RiskResearchResult(ManagedResearchResult):
    """三方最新有效正文在 reports 中，完整讨论和逐次调度指标单独交付。"""

    risk_debate_state: RiskDebateState | None
    risk_metrics: dict[str, Any]
    risk_assessment_status: str = "not_enabled"
    risk_assessment_error: str | None = None
    risk_assessment_metrics: dict[str, Any] | None = None
    final_trade_decision: dict[str, Any] | None = None
    trader_investment_plan: str = ""
    final_brief_metrics: dict[str, Any] | None = None
    final_brief_error: str | None = None
