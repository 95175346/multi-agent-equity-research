"""追加防御发言，保留其他角色历史。"""

from collections.abc import Callable

from ..agents.safe_analyst import SafeAnalystOutput
from .handoff import RiskHandoff


def make_safe_node(agent: Callable[[RiskHandoff], SafeAnalystOutput]):
    def safe_node(handoff: RiskHandoff) -> dict:
        handoff = RiskHandoff.model_validate(handoff)
        previous = handoff.risk_debate_state
        previous.require_next("Safe")
        output = agent(handoff)
        debate = previous.append("Safe", output.safe_opinion)
        return {
            "safe_opinion": output.safe_opinion,
            "risk_debate_state": debate.model_dump(mode="json"),
            "safe_metrics": output.model_dump(mode="json", exclude={"safe_opinion"}),
        }

    return safe_node
