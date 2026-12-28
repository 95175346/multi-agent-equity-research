"""只使用已交接的材料和发言，不重新取数。"""

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..prompts.risk_review import quote_options
from ..prompts.safe_analyst import PROMPT_SNAPSHOT_ID, build_safe_prompts
from ..risk.handoff import RiskHandoff
from ..schemas.common import MarketReportAttempt
from ..tools.identifiers import SAFE_ANALYST_ID
from .risk_review import contains_quote, write_risk_opinion


class SafeAnalystOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    safe_opinion: str = Field(pattern=r"\S")
    prompt_snapshot_id: str
    model_attempt: MarketReportAttempt


_HEADINGS = ("情景结论", "主要风险", "最脆弱的假设", "优先验证的公开信号")


def check_risky_quote(text: str, argument: str) -> list[str]:
    """只核对引用来源。是否真的回应了该前提仍须做内容验收。"""
    sections = re.split(r"(?m)^##[ \t]+.+?[ \t]*\r?$", text)
    section = sections[3] if len(sections) == 5 else ""
    quotes = re.findall(r"高弹性原文[：:]\s*「([^」\n]+)」", section.replace("**", ""))
    source = argument.removeprefix("Risky Analyst: ").replace("**", "")
    if not quotes or not all(contains_quote(source, quote) for quote in quotes):
        return ["防御方须在最脆弱的假设中引用可核对的高弹性原文"]
    return []


class SafeAnalystAgent:
    agent_id = SAFE_ANALYST_ID

    def __init__(self, *, model: Any, recover: bool = False) -> None:
        if model is None:
            raise ValueError("防御情景分析师需要模型")
        self._model = model
        self._recover = recover

    def __call__(self, request: RiskHandoff) -> SafeAnalystOutput:
        request = RiskHandoff.model_validate(request)
        system, user = build_safe_prompts(request)
        if self._recover:
            risky = request.risk_debate_state.current_risky_response.removeprefix("Risky Analyst: ")
            user += quote_options("高弹性", risky)
        report, attempt = write_risk_opinion(
            self._model, request, system, user, _HEADINGS, recover=self._recover,
            check_role=lambda text: check_risky_quote(text, request.risk_debate_state.current_risky_response),
        )
        return SafeAnalystOutput(
            safe_opinion=report, prompt_snapshot_id=PROMPT_SNAPSHOT_ID, model_attempt=attempt,
        )
