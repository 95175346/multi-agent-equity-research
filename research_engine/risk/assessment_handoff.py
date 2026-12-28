"""把第四阶段正式交付的材料转成风险评估师的输入。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..reports.metric_scope import build_metric_scope
from ..workflow.state import ResearchWorkflowState
from .handoff import RiskMaterials
from .mode import RiskMode
from .state import SPEAKERS, RiskDebateState, RiskHandoffError


class RiskAssessmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    task_id: str
    symbol: str
    analysis_date: str
    investment_plan: str
    manager_degraded: bool = False
    risky_opinion: str
    safe_opinion: str
    neutral_opinion: str
    risk_mode: RiskMode
    coverage: Literal["complete", "prior_round", "partial"]
    delivered_round: int | None = None
    metric_scope: str = ""
    analyst_reports: dict[str, str] = Field(default_factory=dict)


def build_risk_assessment_input(state: ResearchWorkflowState) -> RiskAssessmentInput:
    """只读终态。允许基于已验证裁决和缺失观点做有限审阅。"""
    metrics = state["risk_metrics"]
    if (state["node_status"].get("risk_handoff") != "completed" or not metrics
            or metrics.get("status") not in {"completed", "failed"}):
        raise RiskHandoffError("风险研究没有完成有效交接或尚未结束")
    try:
        materials = RiskMaterials.model_validate(state["risk_materials"])
        debate = RiskDebateState.model_validate(state["risk_debate_state"])
    except ValueError:
        raise RiskHandoffError("风险交接材料或讨论快照无效") from None

    identity = (state["task_id"], state["symbol"], state["analysis_date"], state["investment_plan"])
    if (identity != (materials.task_id, materials.symbol, materials.analysis_date, materials.investment_plan)
            or not materials.investment_plan.strip()):
        raise RiskHandoffError("风险交接与本次任务或研究裁决不一致")

    opinions = {f"{speaker.lower()}_opinion": state[f"{speaker.lower()}_opinion"] for speaker in SPEAKERS}
    for speaker, opinion in zip(SPEAKERS, opinions.values(), strict=True):
        expected = f"{speaker} Analyst: {opinion}" if opinion.strip() else ""
        if getattr(debate, f"current_{speaker.lower()}_response") != expected:
            raise RiskHandoffError("风险观点与交付快照不一致")

    mode = state["risk_mode"]
    if mode != metrics.get("mode"):
        raise RiskHandoffError("风险讨论模式与交付记录不一致")
    complete = metrics["status"] == "completed"
    coverage = "complete" if complete else "partial"
    delivered_round = None
    if mode == "self_debate":
        expected = RiskDebateState()
        if complete:
            expected = expected.append_self_debate(*opinions.values())
        if debate != expected:
            raise RiskHandoffError("单节点风险讨论交付与定稿不一致")
    elif mode == "serial":
        rounds, remainder = divmod(debate.count, len(SPEAKERS))
        debate.require_next(SPEAKERS[remainder])
        if complete and (remainder or not rounds or rounds != metrics.get("max_rounds")):
            raise RiskHandoffError("串行风险讨论未完成预定轮次")
        if rounds:
            delivered_round = rounds
            if not complete:
                coverage = "prior_round"
                if remainder:
                    # 某些节点异常只停止调度。此时最新字段可能混有后续发言，取上一完整轮。
                    end = rounds * len(SPEAKERS)
                    turns = metrics["turns"][end - len(SPEAKERS):end]
                    if len(turns) != len(SPEAKERS) or any(turn["status"] != "completed" for turn in turns):
                        raise RiskHandoffError("上一完整轮的风险观点不可用")
                    previous = "".join(
                        f"\n{speaker} Analyst: {turn['output_text']}" for speaker, turn in zip(SPEAKERS, turns)
                    )
                    trailing = "".join(
                        f"\n{getattr(debate, f'current_{speaker.lower()}_response')}"
                        for speaker in SPEAKERS[:remainder]
                    )
                    if not debate.history.endswith(previous + trailing):
                        raise RiskHandoffError("上一完整轮的风险观点与讨论历史不一致")
                    opinions = dict(zip(opinions, (turn["output_text"] for turn in turns), strict=True))
    else:
        raise RiskHandoffError("未知的风险讨论模式")

    return RiskAssessmentInput(
        task_id=materials.task_id, symbol=materials.symbol, analysis_date=materials.analysis_date,
        investment_plan=materials.investment_plan, manager_degraded=materials.manager_degraded,
        risk_mode=mode, coverage=coverage,
        delivered_round=delivered_round, **opinions,
        metric_scope=build_metric_scope(state.get("branch_results")),
        analyst_reports=dict(materials.analyst_reports),
    )
