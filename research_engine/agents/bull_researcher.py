"""不取数、无工具的研究版乐观情景研究员。"""

from __future__ import annotations

import re
from typing import Any

from ..debate.state import DebateParticipantResult
from ..prompts.bull_researcher import PROMPT_SNAPSHOT_ID, build_bull_researcher_prompts
from .researcher_reply import researcher_reply
from ..schemas.researcher import BullResearcherInput, BullResearcherOutput


_SOURCE_MARKER = re.compile(r"【([^】\n]{1,80})】")
_SOURCE_TO_REPORT = {
    "市场分析": "market_report",
    "市场报告": "market_report",
    "技术分析": "market_report",
    "基本面分析": "fundamentals_report",
    "基本面报告": "fundamentals_report",
    "新闻分析": "news_report",
    "新闻报告": "news_report",
    "筹码分析": "chip_report",
    "估值分析": "valuation_report",
    "情绪分析": "sentiment_report",
    "情绪报告": "sentiment_report",
    "社交媒体分析": "sentiment_report",
    "大盘分析": "index_report",
    "大盘环境分析": "index_report",
    "板块分析": "sector_report",
    "行业分析": "sector_report",
}


class BullResearcherAgent:
    """读取首轮上游报告并生成一份乐观情景研究论证。"""

    def __init__(self, *, model: Any, agent_id: str = "research_bull_researcher") -> None:
        self._model = model
        self.agent_id = agent_id

    def __call__(self, request: BullResearcherInput) -> BullResearcherOutput:
        request = BullResearcherInput.model_validate(request)
        prompts = build_bull_researcher_prompts(request)
        report, model_attempt = researcher_reply(
            self._model, "乐观研究员", prompts.system, prompts.user + request.checks.instruction, request.checks,
        )

        snapshot = {
            **request.reports,
            "round_number": str(request.round_number),
            "market_name": request.market_name,
            "currency_name": request.currency_name,
            "currency_symbol": request.currency_symbol,
            "historical_context": request.historical_context,
            "opponent_latest_report": request.opponent_latest_report,
            "past_lessons": request.past_lessons,
        }
        provided_sources = {
            label for label, field in _SOURCE_TO_REPORT.items()
            if field in request.reports
        }
        # 这里只核对来源标签是否对应本轮实际输入，不验证标签覆盖下的事实真伪。
        cited_sources = list(dict.fromkeys(
            label for label in _SOURCE_MARKER.findall(report)
            if label in provided_sources
        ))
        turn = DebateParticipantResult(
            speaker="bull",
            status="completed",
            input_snapshot=snapshot,
            output_text=report,
            decision_basis=cited_sources,
            model_attempt=model_attempt.model_dump(mode="json"),
        )
        return BullResearcherOutput(
            bull_report=report,
            turn=turn,
            prompt_snapshot_id=PROMPT_SNAPSHOT_ID,
            model_attempt=model_attempt,
        )
