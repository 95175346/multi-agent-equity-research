"""串行风险讨论的发言顺序、轮次与历史一致性。"""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..debate.state import ResearchDepth


SPEAKERS = ("Risky", "Safe", "Neutral")
RISK_NODES = tuple(f"{speaker.lower()}_analyst" for speaker in SPEAKERS)
SELF_DEBATE_NODE = "risk_self_debate"
RISK_ROUNDS: dict[ResearchDepth, int] = {"快速": 1, "基础": 1, "标准": 2, "深度": 2, "全面": 3}
# 原版以换行及角色前缀分隔发言。正文中保留该标记会伪造新的发言边界。
_BOUNDARY = re.compile(r"\n(?=(?:Risky|Safe|Neutral) Analyst: )")


class RiskHandoffError(ValueError):
    """仅暴露交接失败原因，不在错误中携带报告正文。"""


class RiskDebateState(BaseModel):
    """只记录第四阶段发言，不继承第二阶段的讨论次数和历史。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    history: str = ""
    risky_history: str = ""
    safe_history: str = ""
    neutral_history: str = ""
    latest_speaker: Literal["", "Risky", "Safe", "Neutral", "SelfDebate"] = ""
    current_risky_response: str = ""
    current_safe_response: str = ""
    current_neutral_response: str = ""
    judge_decision: str = ""
    count: int = Field(default=0, ge=0)

    def require_next(self, speaker: str) -> None:
        """校验顺序、各角色历史、最新回应及裁决边界，允许第二、三轮重入。"""
        if speaker != SPEAKERS[self.count % len(SPEAKERS)]:
            raise RiskHandoffError("风险讨论发言顺序不符")
        parts = _BOUNDARY.split(self.history)
        if parts[0] or len(parts) != self.count + 1:
            raise RiskHandoffError("风险讨论历史与有效发言次数不符")
        expected = RiskDebateState()
        for index, argument in enumerate(parts[1:]):
            role = SPEAKERS[index % len(SPEAKERS)]
            prefix = f"{role} Analyst: "
            if not argument.startswith(prefix) or not argument[len(prefix):].strip():
                raise RiskHandoffError("风险讨论历史缺少发言或角色顺序错误")
            expected = expected.append(role, argument[len(prefix):])
        if self != expected:
            raise RiskHandoffError("风险讨论历史、最新回应或裁决状态不一致")

    def append(self, speaker: str, opinion: str) -> "RiskDebateState":
        if speaker != SPEAKERS[self.count % len(SPEAKERS)] or not opinion.strip() or _BOUNDARY.search(opinion):
            raise RiskHandoffError("风险发言为空、顺序错误或包含额外发言标记")
        role = speaker.lower()
        argument = f"{speaker} Analyst: {opinion}"
        return self.model_copy(update={
            "history": self.history + "\n" + argument,
            f"{role}_history": getattr(self, f"{role}_history") + "\n" + argument,
            f"current_{role}_response": argument,
            "latest_speaker": speaker,
            "count": self.count + 1,
        })

    def append_self_debate(self, risky: str, safe: str, neutral: str) -> "RiskDebateState":
        """单节点开始前必须为空状态，三个定稿一次性写入且不伪装成多轮。"""
        if self != RiskDebateState():
            raise RiskHandoffError("单节点自我辩论需要空的讨论历史")
        debate = self.append("Risky", risky).append("Safe", safe).append("Neutral", neutral)
        return debate.model_copy(update={"latest_speaker": "SelfDebate"})
