"""单节点三视角自我辩论。一次模型调用，三段都通过检查才交付。"""

from typing import Any

from langchain_core.messages import SystemMessage
from pydantic import BaseModel, ConfigDict, Field

from ..prompts.risk_self_debate import (
    PROMPT_SNAPSHOT_ID,
    build_risk_self_debate_prompts,
)
from ..reports.writer import write_report
from ..risk.handoff import RiskHandoff, RiskHandoffError
from ..risk.self_debate import (
    SelfDebateRejected,
    check_self_debate_response,
    parse_self_debate_response,
)
from ..risk.state import RiskDebateState
from ..schemas.common import MarketReportAttempt
from ..tools.identifiers import RISK_SELF_DEBATE_ID
from .risk_review import content_issues, risk_attempt


class RiskSelfDebateOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    risky_opinion: str = Field(pattern=r"\S")
    safe_opinion: str = Field(pattern=r"\S")
    neutral_opinion: str = Field(pattern=r"\S")
    prompt_snapshot_id: str
    model_attempt: MarketReportAttempt


class RiskSelfDebateAgent:
    agent_id = RISK_SELF_DEBATE_ID

    def __init__(self, *, model: Any, recover: bool = False) -> None:
        if model is None:
            raise ValueError("单节点自我辩论需要模型")
        self._model = model
        self._recover = recover

    def __call__(self, request: RiskHandoff) -> RiskSelfDebateOutput:
        request = RiskHandoff.model_validate(request)
        if request.risk_debate_state != RiskDebateState():
            raise RiskHandoffError("单节点自我辩论只能从空讨论历史启动")
        system, user = build_risk_self_debate_prompts(request.materials)

        def check(text: str) -> list[str]:
            # 三段结构是交付条件。事实边界和观点质量写入告警，不阻断非空响应。
            return check_self_debate_response(text)

        from ..reports.writer import ReportDraftError

        try:
            report, attempts = write_report(
                self._model, [SystemMessage(content=system)], user,
                check_layout=check, recover=self._recover,
                retry_instruction=(
                    "按高弹性、防御、基准顺序各输出一段非空观点。"
                    "避免交易建议和无法由本次材料支持的历史价格区间。"
                ),
            )
        except ReportDraftError as exc:
            issues = exc.attempts[-1].issues if exc.attempts else []
            if any("模型成稿请求失败" in issue for issue in issues):
                raise
            raise SelfDebateRejected(exc.attempts) from exc
        if attempts[-1].issues:
            raise SelfDebateRejected(attempts)
        opinions = parse_self_debate_response(report)
        diagnostics = content_issues(report) + request.materials.checks.issues(report)
        attempt = attempts[-1].model_copy(update={
            "issues": list(dict.fromkeys((*attempts[-1].issues, *diagnostics))),
        })
        attempts[-1] = attempt
        return RiskSelfDebateOutput(
            risky_opinion=opinions.risky_opinion,
            safe_opinion=opinions.safe_opinion,
            neutral_opinion=opinions.neutral_opinion,
            prompt_snapshot_id=PROMPT_SNAPSHOT_ID,
            model_attempt=risk_attempt(attempts, report),
        )
