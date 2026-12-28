"""高弹性情景审阅。只生成上修条件和证据门槛，不自行取数。"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..prompts.risky_analyst import PROMPT_SNAPSHOT_ID, build_risky_prompts
from ..risk.handoff import RiskHandoff
from ..schemas.common import MarketReportAttempt
from ..tools.identifiers import RISKY_ANALYST_ID
from .risk_review import write_risk_opinion


class RiskyAnalystOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    risky_opinion: str = Field(pattern=r"\S")
    prompt_snapshot_id: str
    model_attempt: MarketReportAttempt


_HEADINGS = ("情景结论", "主要支撑证据", "脆弱点与约束", "继续验证的公开信号")


class RiskyAnalystAgent:
    agent_id = RISKY_ANALYST_ID

    def __init__(self, *, model: Any, recover: bool = False) -> None:
        if model is None:
            raise ValueError("高弹性情景分析师需要模型")
        self._model = model
        self._recover = recover

    def __call__(self, request: RiskHandoff) -> RiskyAnalystOutput:
        request = RiskHandoff.model_validate(request)
        system, user = build_risky_prompts(request)
        report, attempt = write_risk_opinion(self._model, request, system, user, _HEADINGS, recover=self._recover)
        return RiskyAnalystOutput(
            risky_opinion=report, prompt_snapshot_id=PROMPT_SNAPSHOT_ID, model_attempt=attempt,
        )
