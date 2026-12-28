"""市场分析师的行情证据与输出结构。"""

from pydantic import BaseModel, ConfigDict, Field

from .common import MarketReportAttempt, ToolCallRecord


class MarketEvidence(BaseModel):
    """供第一阶段图执行的行情证据结构。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    symbol: str
    requested_date: str
    actual_data_date: str
    close: float
    change_percent: float
    volume_shares: int
    indicators: dict[str, float] = Field(default_factory=dict)
    source: str


class MarketAnalystOutput(BaseModel):
    """市场分析师节点返回给图 State 的公开输出。"""

    report: str
    tool_call_records: list[ToolCallRecord] = Field(default_factory=list)
    report_checks: list[str] = Field(default_factory=list)
    report_attempts: list[MarketReportAttempt] = Field(default_factory=list)
