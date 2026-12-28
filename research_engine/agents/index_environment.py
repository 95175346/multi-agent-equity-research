"""研究版大盘 Agent：节点内综合取数，随后只将证据交给成稿模型。"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from ..prompts.index_environment import build_index_environment_prompts
from ..reports.writer import ReportDraftError, write_report
from ..schemas.common import ToolCallRecord
from ..schemas.index_environment import (
    IndexEnvironmentAnalystOutput,
    IndexEnvironmentEvidence,
    IndexEnvironmentRequest,
    IndexEvidenceSection,
)


_SECTION_TITLES = {
    "index_trend": ("主要指数走势分析", "指数走势分析失败"),
    "market_breadth": ("市场宽度分析",),
    "market_environment": ("市场环境评估",),
    "market_cycle": ("市场周期判断",),
}
_ACTUAL_DATE = re.compile(
    r"(?:最新有效日线日期|实际数据日期|实际取数日期|最新交易日|数据日期)"
    r"\s*[:：]?\s*(20\d{2}-\d{2}-\d{2})"
)
_AGGREGATE_DATE = re.compile(
    r"大盘分析师综合报告\s*\n[^\n]*?(?<!请求)分析日期\s*[:：]\s*(20\d{2}-\d{2}-\d{2})"
)
_NUMBER = re.compile(r"(?:指数|涨跌|成交|均线|家数|市值|MA|RSI|DIF|DEA)[^\n:：]{0,18}[:：]?\s*[-+]?\d+(?:\.\d+)?", re.I)


class IndexEnvironmentReportError(ReportDraftError):
    """成稿失败时保留已获取的大盘证据。"""

    def __init__(self, error: ReportDraftError, evidence: IndexEnvironmentEvidence) -> None:
        super().__init__(error.attempts)
        self.evidence = evidence
        self.tool_call_records: list[ToolCallRecord] = []


def _split_aggregate_report(text: str) -> dict[str, str]:
    positions = sorted(
        (text.find(title), key, title)
        for key, titles in _SECTION_TITLES.items()
        for title in titles
        if text.find(title) >= 0
    )
    sections: dict[str, str] = {}
    for index, (start, key, _title) in enumerate(positions):
        end = positions[index + 1][0] if index + 1 < len(positions) else len(text)
        sections[key] = text[start:end].strip()
    return sections


def _classify_section(text: str | None, source: str) -> IndexEvidenceSection:
    if not text:
        return IndexEvidenceSection(
            status="not_attempted", source=source, reason="综合取数报告未单独返回该维度",
        )
    actual_match = _ACTUAL_DATE.search(text)
    actual_date = date.fromisoformat(actual_match.group(1)) if actual_match else None
    if any(marker in text for marker in ("❌", "获取失败", "查询失败", "无法连接", "调用失败", "分析失败", "评估失败", "判断失败")):
        return IndexEvidenceSection(status="error", source=source, actual_data_date=actual_date, reason=text[:1000])
    if any(marker in text for marker in ("暂无", "数据不足", "未取得", "无可用数据", "未提供")) and not _NUMBER.search(text):
        return IndexEvidenceSection(status="missing", source=source, actual_data_date=actual_date, reason=text[:1000])
    return IndexEvidenceSection(status="available", source=source, actual_data_date=actual_date, data=text)


def _build_evidence(request: IndexEnvironmentRequest, text: str) -> IndexEnvironmentEvidence:
    source_report = text.strip()
    source = "固定样例" if "固定样例" in source_report else "研究版/大盘/AKShare"
    # 原版综合报告头的“分析日期”来自交易日归一化结果，可作为实际日期。
    date_match = _ACTUAL_DATE.search(source_report) or _AGGREGATE_DATE.search(source_report)
    actual_date = date.fromisoformat(date_match.group(1)) if date_match else None
    if not source_report:
        aggregate = IndexEvidenceSection(status="error", source=source, reason="综合取数函数返回空结果")
    elif source_report.startswith("❌") or "综合大盘分析失败:" in source_report:
        aggregate = IndexEvidenceSection(status="error", source=source, reason=source_report[:1000])
    else:
        aggregate = IndexEvidenceSection(
            status="available", source=source, actual_data_date=actual_date, data=source_report,
        )

    sections = _split_aggregate_report(source_report)
    not_returned = lambda: IndexEvidenceSection(
        status="not_attempted",
        source=source,
        reason="综合取数入口未单独查询该维度",
    )
    return IndexEnvironmentEvidence(
        requested_date=request.requested_date,
        aggregate_report=aggregate,
        china_market_overview=not_returned(),
        index_trend=_classify_section(sections.get("index_trend"), source),
        market_overview=not_returned(),
        market_breadth=_classify_section(sections.get("market_breadth"), source),
        market_environment=_classify_section(sections.get("market_environment"), source),
        market_cycle=_classify_section(sections.get("market_cycle"), source),
        northbound_flow=not_returned(),
        margin_trading=not_returned(),
        limit_statistics=not_returned(),
        index_technical=not_returned(),
    )


class IndexEnvironmentAnalystAgent:
    """执行顺序与原版一致：综合取数函数先运行，模型随后解读结果。"""

    def __init__(self, *, model: Any, fetch_report: Callable[[str], str]) -> None:
        self._model = model
        self._fetch_report = fetch_report

    def __call__(
        self, request: IndexEnvironmentRequest | Mapping[str, object]
    ) -> IndexEnvironmentAnalystOutput:
        parsed = IndexEnvironmentRequest.model_validate(request)
        raw_report = str(self._fetch_report(parsed.requested_date.isoformat()))
        evidence = _build_evidence(parsed, raw_report)
        prompts = build_index_environment_prompts(parsed)

        # 不把原版 user_prompt 的工具调用清单或工具往返消息交给成稿模型。
        messages = [
            SystemMessage(content=prompts.system),
            HumanMessage(content=(
                "以下是 Agent 节点已完成的综合取数结果。请只解读这些证据，不要请求、生成或复述工具调用。\n\n"
                f"{raw_report}"
            )),
        ]
        try:
            report, attempts = write_report(
                self._model,
                messages,
                prompts.analysis,
                check_layout=lambda _: [],
                retry_instruction="",
            )
        except ReportDraftError as exc:
            raise IndexEnvironmentReportError(exc, evidence) from exc

        return IndexEnvironmentAnalystOutput(
            report=report,
            evidence=evidence,
            tool_call_records=[],
            report_attempts=attempts,
        )
