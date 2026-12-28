"""追加高弹性发言，保留其他角色历史。"""

from collections.abc import Callable

from ..agents.risky_analyst import RiskyAnalystOutput
from .handoff import RiskHandoff


def make_risky_node(agent: Callable[[RiskHandoff], RiskyAnalystOutput]):
    def risky_node(handoff: RiskHandoff) -> dict:
        handoff = RiskHandoff.model_validate(handoff)
        previous = handoff.risk_debate_state
        previous.require_next("Risky")
        output = agent(handoff)
        debate = previous.append("Risky", output.risky_opinion)
        return {
            "risky_opinion": output.risky_opinion,
            "risk_debate_state": debate.model_dump(mode="json"),
            "risky_metrics": output.model_dump(mode="json", exclude={"risky_opinion"}),
        }

    return risky_node
