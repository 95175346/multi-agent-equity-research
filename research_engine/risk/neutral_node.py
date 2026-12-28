"""追加基准发言，保留其他角色历史。"""

from collections.abc import Callable

from ..agents.neutral_analyst import NeutralAnalystOutput
from .handoff import RiskHandoff


def make_neutral_node(agent: Callable[[RiskHandoff], NeutralAnalystOutput]):
    def neutral_node(handoff: RiskHandoff) -> dict:
        handoff = RiskHandoff.model_validate(handoff)
        previous = handoff.risk_debate_state
        previous.require_next("Neutral")
        output = agent(handoff)
        debate = previous.append("Neutral", output.neutral_opinion)
        return {
            "neutral_opinion": output.neutral_opinion,
            "risk_debate_state": debate.model_dump(mode="json"),
            "neutral_metrics": output.model_dump(mode="json", exclude={"neutral_opinion"}),
        }

    return neutral_node
