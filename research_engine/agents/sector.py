"""研究版板块 Agent：节点内调用综合取数函数，再基于证据成稿。"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from ..prompts.sector import build_sector_prompts
from ..reports.writer import ReportDraftError, write_report
from ..reports.sector_checks import check_sector_report
from ..schemas.common import ToolCallRecord
from ..schemas.sector import (
    SectorAnalystOutput,
    SectorEvidence,
    SectorEvidenceSection,
    SectorRequest,
)


_SECTION_TITLES = {
    "sector_performance": ("板块表现分析报告", "板块表现分析失败"),
    "sector_fund_flow": ("板块资金流向与轮动分析", "板块轮动分析失败"),
    "peer_comparison": ("同业对比分析报告", "同业对比分析失败"),
}
_ACTUAL_DATE = re.compile(
    r"(?:最新有效日线日期|实际数据日期|实际取数日期|最新交易日|数据日期)"
    r"\s*[:：]?\s*(20\d{2}-\d{2}-\d{2})"
)


class SectorReportError(ReportDraftError):
    """成稿失败时保留已经取得的板块证据。"""

    def __init__(self, error: ReportDraftError, evidence: SectorEvidence) -> None:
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


def _classify_section(text: str | None, source: str) -> SectorEvidenceSection:
    if not text:
        return SectorEvidenceSection(
            status="not_attempted", source=source, reason="综合取数报告未单独返回该维度",
        )
    date_match = _ACTUAL_DATE.search(text)
    actual_date = date.fromisoformat(date_match.group(1)) if date_match else None
    if any(marker in text for marker in ("❌", "获取失败", "查询失败", "无法连接", "调用失败", "分析失败")):
        return SectorEvidenceSection(status="error", source=source, actual_data_date=actual_date, reason=text[:1000])
    if any(marker in text for marker in (
        "暂无", "数据不足", "未取得", "无可用数据", "未提供", "无法获取股票",
    )):
        return SectorEvidenceSection(status="missing", source=source, actual_data_date=actual_date, reason=text[:1000])
    return SectorEvidenceSection(status="available", source=source, actual_data_date=actual_date, data=text)


def _build_evidence(request: SectorRequest, text: str) -> SectorEvidence:
    source_report = text.strip()
    source = "固定样例" if "固定样例" in source_report else "研究版/板块/AKShare"
    if not source_report or source_report.startswith("❌") or "综合板块分析失败:" in source_report:
        reason = source_report[:1000] or "综合取数函数返回空结果"
        failed = SectorEvidenceSection(status="error", source=source, reason=reason)
        return SectorEvidence(
            symbol=request.symbol,
            requested_date=request.requested_date,
            aggregate_report=failed,
            sector_performance=failed,
            sector_fund_flow=failed,
            peer_comparison=failed,
        )

    sections = _split_aggregate_report(source_report)
    missing_industry_message = f"无法获取股票 {request.symbol} 的行业信息"
    rotation_start = source_report.find(_SECTION_TITLES["sector_fund_flow"][0])
    if rotation_start >= 0:
        # 原版子函数在行业字段缺失时只返回提示文本，不输出自己的章节标题。
        # 综合报告顺序仍是板块表现、资金轮动、同行对比，可用轮动标题定位两侧提示。
        performance_warning = source_report.find(missing_industry_message)
        if (
            "sector_performance" not in sections
            and 0 <= performance_warning < rotation_start
        ):
            sections["sector_performance"] = source_report[performance_warning:rotation_start].strip()

        peer_warning = source_report.find(missing_industry_message, rotation_start + 1)
        if "peer_comparison" not in sections and peer_warning >= 0:
            conclusion_start = source_report.find("📋 分析结论", peer_warning)
            peer_end = conclusion_start if conclusion_start >= 0 else len(source_report)
            sections["peer_comparison"] = source_report[peer_warning:peer_end].strip()

            flow_text = sections.get("sector_fund_flow")
            if flow_text:
                sections["sector_fund_flow"] = flow_text.split(missing_industry_message, 1)[0].strip()

    date_match = _ACTUAL_DATE.search(source_report)
    actual_date = date.fromisoformat(date_match.group(1)) if date_match else None
    return SectorEvidence(
        symbol=request.symbol,
        requested_date=request.requested_date,
        aggregate_report=SectorEvidenceSection(
            status="available", source=source, actual_data_date=actual_date, data=source_report,
        ),
        sector_performance=_classify_section(sections.get("sector_performance"), source),
        # 原版综合函数提供的是资金流向与板块轮动组合章节，按原文保留。
        sector_fund_flow=_classify_section(sections.get("sector_fund_flow"), source),
        peer_comparison=_classify_section(sections.get("peer_comparison"), source),
    )


class SectorAnalystAgent:
    def __init__(self, *, model: Any, fetch_report: Callable[[str, str], str]) -> None:
        self._model = model
        self._fetch_report = fetch_report

    def __call__(self, request: SectorRequest | Mapping[str, object]) -> SectorAnalystOutput:
        parsed = SectorRequest.model_validate(request)
        raw_report = str(self._fetch_report(parsed.symbol, parsed.requested_date.isoformat()))
        evidence = _build_evidence(parsed, raw_report)
        prompts = build_sector_prompts(parsed)

        # 成稿模型只接收本节点取得的证据。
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
            raise SectorReportError(exc, evidence) from exc

        return SectorAnalystOutput(
            report=report,
            evidence=evidence,
            tool_call_records=[],
            report_checks=check_sector_report(report, evidence),
            report_attempts=attempts,
        )
