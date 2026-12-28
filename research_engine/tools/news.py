"""研究版新闻工具适配：沿用原版标题筛选、按需明细两个独立入口。"""

from __future__ import annotations

import re
from contextvars import ContextVar
from typing import Callable

from pydantic import BaseModel, ConfigDict, Field

from ..schemas.news import NewsToolResult
from .base import ResearchTool


HEADLINES_TOOL_ID = "get_stock_news_headlines_unified"
DETAILS_TOOL_ID = "get_stock_news_details_unified"
NEWS_TOOL_IDS = (HEADLINES_TOOL_ID, DETAILS_TOOL_ID)
_NEWS_SNAPSHOT = ContextVar("research_news_snapshot", default=None)


class NewsHeadlinesArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(min_length=1, max_length=24)
    curr_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    limit: int = Field(default=12, ge=1, le=30)


class NewsDetailsArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(min_length=1, max_length=24)
    curr_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    news_ids: str = Field(min_length=1, max_length=500)


_NEWS_ID = re.compile(r"\[news_id:\s*([^\]]+)\]", re.IGNORECASE)
_MISSING_MARKERS = (
    "当前未获取到可用新闻标题", "未获取到符合分析日期窗口的新闻数据", "未找到请求的 news_id",
)
_ERROR_MARKERS = ("工具执行失败", "获取失败", "查询失败", "无法连接", "调用失败")


def extract_news_ids(text: str) -> list[str]:
    """只抽取原版工具明确返回的 news_id，供明细调用做白名单校验。"""

    return list(dict.fromkeys(match.strip() for match in _NEWS_ID.findall(text) if match.strip()))


def classify_news_text(text: str, source: str) -> NewsToolResult:
    """把新闻工具返回的 Markdown 保留为证据，并区分数据缺失与调用错误。"""

    content = text.strip()
    if not content:
        reason = "工具返回空结果"
        section = {"status": "error", "source": source, "reason": reason}
    elif not _NEWS_ID.search(content) and any(marker in content for marker in _ERROR_MARKERS):
        section = {"status": "error", "source": source, "reason": content[:1000]}
    elif not _NEWS_ID.search(content) and any(marker in content for marker in _MISSING_MARKERS):
        section = {"status": "missing", "source": source, "reason": content[:1000]}
    else:
        section = {"status": "available", "source": source, "data": content}
    return NewsToolResult(
        evidence=section,
        tool_text=content or "工具返回空结果",
        news_ids=extract_news_ids(content),
    )


def _live_query(database):
    from .ak_news import read_articles

    # 同一执行上下文中也区分装配实例。每次标题调用替换上一份快照。
    owner = object()

    def query(tool_id, arguments):
        ticker, day = arguments["ticker"], arguments["curr_date"]
        key = (owner, ticker, day)
        header = f"{ticker} · 分析日期 {day} · AKShare"
        if tool_id == HEADLINES_TOOL_ID:
            rows, errors = read_articles(database, ticker, day)
            selected = dict(rows[:arguments["limit"]])
            _NEWS_SNAPSHOT.set((key, selected))
            if not selected:
                reason = "查询失败：" + "、".join(errors) if errors else "当前未获取到可用新闻标题"
                return header + "\n" + reason
            lines = [header]
            for news_id, row in selected.items():
                action = "建议查看" if row["priority"] == 2 and row["body"] else "按需查看"
                lines.append(f"- [news_id: {news_id}] {row['title']}\n  时间: {row['stamp']:%F %T} | "
                             f"来源: {row['source']} | 明细建议: {action}")
            return "\n".join(lines)

        current = _NEWS_SNAPSHOT.get()
        articles = current[1] if current and current[0] == key else {}
        lines = [header]
        for news_id in dict.fromkeys(key.strip() for key in arguments["news_ids"].split(",")):
            if news_id in articles:
                row = articles[news_id]
                lines.append(f"## [news_id: {news_id}] {row['title']}\n时间: {row['stamp']:%F %T} | "
                             f"来源: {row['source']} {row['url']}\n{row['body'][:2500] or '仅有标题'}")
        return "\n".join(lines) if len(lines) > 1 else header + "\n未找到请求的 news_id"
    return query


def _build_tools(query: Callable[[str, dict], str], *, demo: bool) -> list[ResearchTool]:
    def headlines(ticker: str, curr_date: str, limit: int = 12) -> dict:
        raw = (
            f"# {ticker} 新闻标题候选\n\n**分析日期**: {curr_date}\n**新闻时间范围**: 固定样例覆盖期\n\n"
            "## 去重后的新闻标题\n- [news_id: demo-news-001] **示例公司公告**\n"
            f"  - 时间: {curr_date} | 来源: 固定样例\n  - 相关性: 90 | 明细建议: 建议查看\n"
            "*固定样例仅用于演示两阶段新闻工具调用。*"
            if demo else query(HEADLINES_TOOL_ID, {"ticker": ticker, "curr_date": curr_date, "limit": limit})
        )
        return classify_news_text(raw, "固定新闻样例" if demo else HEADLINES_TOOL_ID).model_dump(mode="json")

    def details(ticker: str, curr_date: str, news_ids: str) -> dict:
        raw = (
            f"# {ticker} 新闻明细\n\n**分析日期**: {curr_date}\n\n"
            "## [news_id: demo-news-001] 示例公司公告\n- 来源: 固定样例\n- 摘要: 仅用于展示明细阶段。"
            if demo else query(DETAILS_TOOL_ID, {
                "ticker": ticker, "curr_date": curr_date, "news_ids": news_ids,
            })
        )
        return classify_news_text(raw, "固定新闻样例" if demo else DETAILS_TOOL_ID).model_dump(mode="json")

    return [
        ResearchTool(
            tool_id=HEADLINES_TOOL_ID,
            description=(
                "获取目标股票在指定日期窗口内去重后的新闻标题、来源、时间、相关性和明细建议。"
                "这是新闻分析的第一步；必须使用任务给定 ticker 和 curr_date。"
            ),
            arguments_model=NewsHeadlinesArguments,
            function=headlines,
        ),
        ResearchTool(
            tool_id=DETAILS_TOOL_ID,
            description=(
                "按标题阶段返回的 news_id 获取新闻摘要、正文要点和来源明细。"
                "只有标题筛选后确有分析价值时才调用，最多选择 1 至 3 个 ID。"
            ),
            arguments_model=NewsDetailsArguments,
            function=details,
        ),
    ]


def load_news_tools(database=None) -> list[ResearchTool]:
    return _build_tools(_live_query(database), demo=False)


def load_demo_news_tools() -> list[ResearchTool]:
    return _build_tools(_live_query(None), demo=True)
