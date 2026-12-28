"""社交媒体情绪工具适配；保留原版单一 get_stock_sentiment_unified 工具边界。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from ..schemas.social import SocialToolResult
from .base import ResearchTool


SOCIAL_TOOL_ID = "get_stock_sentiment_unified"


class SocialToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(min_length=1, max_length=24)
    curr_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


def classify_social_text(text: str, *, symbol: str, requested_date: str) -> SocialToolResult:
    content = text.strip()
    lowered = content.lower()
    if not content:
        status, reason = "error", "社交情绪工具返回空结果"
        data = None
    elif any(marker in lowered for marker in ("分析失败", "工具执行失败", "无法连接", "调用失败")):
        status, reason, data = "error", content[:1000], None
    elif any(marker in content for marker in ("暂无相关数据", "暂时没有相关数据", "数据不足", "未找到相关数据")):
        status, reason, data = "missing", content[:1000], None
    else:
        status, reason, data = "available", None, content
    return SocialToolResult(
        evidence={
            "symbol": symbol,
            "requested_date": requested_date,
            "status": status,
            "source": SOCIAL_TOOL_ID,
            "data": data,
            "reason": reason,
        },
        tool_text=content or reason or "社交情绪工具没有返回文本",
    )


def _build_tool(*, demo: bool, database=None) -> ResearchTool:
    def invoke(ticker: str, curr_date: str) -> dict:
        if demo:
            raw = (
                f"## 新闻回退情绪摘要（固定样例）\n股票：{ticker}\n分析日期：{curr_date}\n"
                "数据来源：新闻标题回退摘要，非真实社交媒体内容\n数据量：固定演示样例\n"
                "情绪评级：中性\n工具结果未提供平台分布、互动数据或高影响力消息。"
            )
        else:
            from .social_window import query_sentiment

            return query_sentiment(database, ticker, curr_date).model_dump(mode="json")
        return classify_social_text(raw, symbol=ticker, requested_date=curr_date).model_dump(mode="json")

    return ResearchTool(
        tool_id=SOCIAL_TOOL_ID,
        description=(
            "获取指定股票与日期口径下的社交媒体或回退情绪摘要。必须使用任务给定 ticker 和 curr_date。"
            "结果可能来自真实社媒数据，也可能来自新闻回退；须按返回文本说明来源和可用维度。"
        ),
        arguments_model=SocialToolArguments,
        function=invoke,
    )


def load_social_tool(database=None) -> ResearchTool:
    return _build_tool(demo=False, database=database)


def load_demo_social_tool() -> ResearchTool:
    return _build_tool(demo=True)
