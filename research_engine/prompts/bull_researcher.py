"""乐观研究员的本地提示词快照及首轮变量渲染。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from ..schemas.researcher import BullResearcherInput, RESEARCH_REPORT_ORDER
from .template_snapshot import matches_contract, _load_snapshot, build_snapshot_prompts


SNAPSHOT_FILE = "bull_researcher_v2_neutral_v12.json"
PROMPT_SNAPSHOT_ID = "bull_researcher_v2_neutral_v12"
_REPORT_LABELS = {
    "market_report": "市场分析",
    "fundamentals_report": "基本面分析",
    "news_report": "新闻分析",
    "chip_report": "筹码分析",
    "valuation_report": "估值分析",
    "sentiment_report": "情绪分析",
    "index_report": "大盘分析",
    "sector_report": "板块分析",
}


@dataclass(frozen=True)
class BullResearcherPrompts:
    system: str
    user: str


def _format_analyst_reports(reports: Mapping[str, str]) -> str:
    return "\n\n".join(
        f"### 【{_REPORT_LABELS[field]}】\n\n{reports[field]}"
        for field in RESEARCH_REPORT_ORDER
        if field in reports
    )


def build_bull_researcher_prompts(
    request: BullResearcherInput,
) -> BullResearcherPrompts:
    """从已核实的 neutral v12 本地快照构造首轮消息文本。"""

    snapshot = _load_snapshot(SNAPSHOT_FILE)
    if not matches_contract(snapshot, {"snapshot_id": PROMPT_SNAPSHOT_ID}):
        raise ValueError("角色模板标识或输出契约不匹配")

    variables: dict[str, object] = {
        "ticker": request.symbol,
        "company_name": request.company_name,
        "analysis_date": request.analysis_date,
        "historical_context": "\n\n".join(filter(None, (request.historical_context, request.past_lessons))),
        "analyst_reports": _format_analyst_reports(request.reports),
    }
    variables.update({field: request.reports.get(field, "") for field in RESEARCH_REPORT_ORDER})
    system, user = build_snapshot_prompts(SNAPSHOT_FILE, variables)
    return BullResearcherPrompts(system=system, user=user)
