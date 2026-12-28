"""首轮基准情景只权衡已有材料，不取数、不替风险评估师裁决。"""

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..prompts.neutral_analyst import PROMPT_SNAPSHOT_ID, build_neutral_prompts
from ..prompts.risk_review import quote_options
from ..risk.handoff import RiskDebateState, RiskHandoff
from ..schemas.common import MarketReportAttempt
from ..tools.identifiers import NEUTRAL_ANALYST_ID
from .risk_review import contains_quote, write_risk_opinion


class NeutralAnalystOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    neutral_opinion: str = Field(pattern=r"\S")
    prompt_snapshot_id: str
    model_attempt: MarketReportAttempt


_HEADINGS = ("当前最可能的基准情景", "证据权重", "主要约束", "后续观察信号")


def check_neutral_review(text: str, debate: RiskDebateState) -> list[str]:
    """核对两条引文的归属与明确越权的输出。判断是否曲解原意仍需内容验收。"""
    issues = []
    sections = re.split(r"(?m)^##[ \t]+.+?[ \t]*\r?$", text.replace("**", ""))
    first = sections[1] if len(sections) == 5 else ""
    risky = debate.current_risky_response.removeprefix("Risky Analyst: ").replace("**", "")
    safe = debate.current_safe_response.removeprefix("Safe Analyst: ").replace("**", "")
    # 防御报告按 5.3 约定含一段高弹性原文，不能算作防御方自己的主张。
    safe = re.sub(r"高弹性原文[：:]\s*「[^」\n]+」", "\n", safe)
    for label, source in (("高弹性", risky), ("防御", safe)):
        quotes = re.findall(label + r"原文[：:]\s*「([^」\n]+)」", first)
        if not quotes or not all(contains_quote(source, quote) for quote in quotes):
            issues.append(f"首节须引用可核对的{label}方原文")
    if re.search(r'(?m)^\s*(?:#+\s*)?(?:最终(?:风险)?裁决|风险评估师裁决)\s*(?:[：:]|$)'
                 r'|"(?:judge_decision|risk_score)"\s*:', text.replace("**", "")):
        issues.append("基准方不能输出最终风险裁决")
    return issues


class NeutralAnalystAgent:
    agent_id = NEUTRAL_ANALYST_ID

    def __init__(self, *, model: Any, recover: bool = False) -> None:
        if model is None:
            raise ValueError("基准情景分析师需要模型")
        self._model = model
        self._recover = recover

    def __call__(self, request: RiskHandoff) -> NeutralAnalystOutput:
        request = RiskHandoff.model_validate(request)
        system, user = build_neutral_prompts(request)
        if self._recover:
            debate = request.risk_debate_state
            user += quote_options("高弹性", debate.current_risky_response.removeprefix("Risky Analyst: "))
            safe = debate.current_safe_response.removeprefix("Safe Analyst: ")
            # 防御方开场可能复述对方的前提，优先从其风险段选取失效条件。
            risks = safe.partition("## 主要风险")[2].partition("## 最脆弱的假设")[0]
            user += quote_options("防御", risks) or quote_options("防御", safe)
            user += (
                "\n必须按下方骨架逐行填写，保留两行原文标签和「」。括号内填入对应方的连续原句。\n"
                "选取同一前提下两个不同的句子。高弹性方引用上修前提，防御方引用主要风险或失效条件。\n"
                "## 当前最可能的基准情景\n双方共识：…\n高弹性原文：「…」\n防御原文：「…」\n"
                "基准判断与理由：…\n## 证据权重\n…\n## 主要约束\n…\n## 后续观察信号\n…"
            )
        report, attempt = write_risk_opinion(
            self._model, request, system, user, _HEADINGS, recover=self._recover,
            check_role=lambda text: check_neutral_review(text, request.risk_debate_state),
        )
        return NeutralAnalystOutput(
            neutral_opinion=report, prompt_snapshot_id=PROMPT_SNAPSHOT_ID, model_attempt=attempt,
        )
