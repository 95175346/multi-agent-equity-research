"""分析师共用的工具调用与成稿记录。"""

from typing import Any

from pydantic import BaseModel, Field


class ToolCallRecord(BaseModel):
    """工具调用摘要，以及实时行情工具交给模型的结构化证据。"""

    tool_name: str
    arguments: dict[str, Any]
    success: bool
    result_preview: str = ""
    error: str | None = None
    evidence: dict[str, Any] | None = None


class MarketReportAttempt(BaseModel):
    """成稿响应的停止原因、用量和完整性错误。"""

    model: str | None = None
    finish_reason: str | None = None
    max_tokens: int | None = None
    duration_ms: int = 0
    token_usage: dict[str, int] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)
    retry_history: list[dict[str, Any]] = Field(default_factory=list)
