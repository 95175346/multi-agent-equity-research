"""单节点自我辩论节点。只有整份响应通过检查，才写入三份观点和讨论历史。"""

from collections.abc import Callable
from time import perf_counter

from ..agents.risk_review import risk_attempt
from ..reports.writer import ReportDraftError
from ..workflow.state import ResearchWorkflowState
from .handoff import RiskHandoff, RiskHandoffError
from .self_debate import SelfDebateRejected
from .state import RISK_NODES, SELF_DEBATE_NODE, RiskDebateState


def make_self_debate_node(agent: Callable):
    def execute(state: ResearchWorkflowState) -> dict:
        started = perf_counter()
        metrics = dict(state["risk_metrics"])
        turn = {"node": SELF_DEBATE_NODE, "number": 1, "status": "pending"}
        try:
            if metrics.get("mode") != "self_debate" or metrics.get("status") != "running":
                raise RiskHandoffError("当前调度状态不允许启动单节点自我辩论")
            request = RiskHandoff(
                materials=state["risk_materials"],
                risk_debate_state=state["risk_debate_state"],
            )
            output = agent(request)
            debate = request.risk_debate_state.append_self_debate(
                output.risky_opinion, output.safe_opinion, output.neutral_opinion,
            )
        except Exception as exc:
            degraded = isinstance(exc, SelfDebateRejected)
            if isinstance(exc, ReportDraftError):
                turn["model_attempt"] = risk_attempt(exc.attempts).model_dump(mode="json")
            error = f"单节点自我辩论失败（{type(exc).__name__}）"
            turn.update(status="failed", error=error, degraded=degraded,
                        duration_ms=round((perf_counter() - started) * 1000))
            metrics.update(status="failed", error=error, degraded=degraded,
                           scheduled_count=1, valid_opinions=0)
            metrics["turns"] = [*metrics["turns"], turn]
            return {
                "risk_metrics": metrics,
                "node_status": {SELF_DEBATE_NODE: "failed", **dict.fromkeys(RISK_NODES, "skipped")},
            }
        turn.update(
            status="completed",
            prompt_snapshot_id=output.prompt_snapshot_id,
            model_attempt=output.model_attempt.model_dump(mode="json"),
            duration_ms=round((perf_counter() - started) * 1000),
        )
        metrics.update(status="completed", scheduled_count=1, valid_opinions=3, degraded=False)
        metrics["turns"] = [*metrics["turns"], turn]
        return {
            "risky_opinion": output.risky_opinion,
            "safe_opinion": output.safe_opinion,
            "neutral_opinion": output.neutral_opinion,
            "risk_debate_state": debate.model_dump(mode="json"),
            "risk_metrics": metrics,
            "node_status": {SELF_DEBATE_NODE: "completed", **dict.fromkeys(RISK_NODES, "skipped")},
        }

    return execute
