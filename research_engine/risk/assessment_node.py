"""风险评估节点把第四阶段交付交给 Agent，再把正文写入 State。"""

from collections.abc import Callable
from time import perf_counter

from ..schemas.risk_manager import RiskAssessmentRun
from ..workflow.state import ResearchWorkflowState
from .assessment_handoff import build_risk_assessment_input


def make_risk_assessment_node(agent: Callable):
    def assess(state: ResearchWorkflowState) -> dict:
        started = perf_counter()
        try:
            request = build_risk_assessment_input(state)
            run = RiskAssessmentRun.model_validate(agent(request))
            if run.task_id != state["task_id"]:
                raise ValueError("风险评估结果与当前任务不匹配")
        except Exception as exc:
            return {
                "risk_assessment_status": "failed",
                "risk_assessment_error": type(exc).__name__,
                "node_status": {"risk_assessment": "failed"},
                "risk_assessment_metrics": {"duration_ms": round((perf_counter() - started) * 1000),
                                            "error": type(exc).__name__},
            }

        debate = dict(state.get("risk_debate_state") or {})
        debate["judge_decision"] = run.report
        return {
            "risk_assessment": run.report,
            "risk_assessment_status": run.validation_status,
            "risk_assessment_error": run.validation_error,
            "risk_assessment_metrics": {
                "prompt_snapshot_id": run.prompt_snapshot_id,
                "attempts": run.attempts,
                "validation_status": run.validation_status,
                "validation_error": run.validation_error,
                "duration_ms": round((perf_counter() - started) * 1000),
            },
            "risk_debate_state": debate,
            "final_trade_decision": run.final_trade_decision,
            "node_status": {"risk_assessment": "completed"},
        }

    return assess
