"""两种风险研究模式共用的第三阶段交接入口，不调用 Agent 或读取数据库。"""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from ..debate.handoff import ReportStatus
from ..debate.manager_handoff import build_research_manager_input
from ..reports.evidence_checks import EvidenceChecks
from ..schemas.research_manager import ManagerRun, ResearchManagerOutput
from ..schemas.researcher import ResearchReportField
from ..tools.identifiers import RESEARCH_MANAGER_ID
from ..workflow.models import JudgedDebateState
from ..workflow.state import ResearchWorkflowState
from .state import RiskDebateState, RiskHandoffError


class RiskMaterials(BaseModel):
    """仅包含经理裁决、最新多空正文和本期分析材料，不传递上游消息或记忆。"""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    task_id: str = Field(pattern=r"\S")
    symbol: str = Field(pattern=r"^[0-9]{6}$")
    analysis_date: str
    investment_plan: str
    manager_degraded: bool = False
    bull_report: str
    bear_report: str
    analyst_reports: dict[ResearchReportField, str]
    report_status: dict[ResearchReportField, ReportStatus]
    checks: EvidenceChecks
    metric_scope: str = ""


class RiskHandoff(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    materials: RiskMaterials
    risk_debate_state: RiskDebateState = Field(default_factory=RiskDebateState)


def build_risk_handoff(state: ResearchWorkflowState) -> RiskHandoff:
    """仅在进入风险阶段时调用一次。上游不完整或快照发生变化时阻断交接。"""
    try:
        return _validated_handoff(state)
    except RiskHandoffError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError):
        raise RiskHandoffError("风险交接失败：上游状态、研究材料或裁决结构无效") from None


def _validated_handoff(state: ResearchWorkflowState) -> RiskHandoff:
    metrics = state["manager_metrics"]
    if (state["node_status"].get("research_manager") != "completed" or not metrics
            or metrics.get("status") != "completed" or metrics.get("error")):
        raise RiskHandoffError("研究经理未成功完成，不启动风险研究")
    plan = state["investment_plan"]
    if not isinstance(plan, str) or not plan.strip():
        raise RiskHandoffError("研究经理裁决为空")
    judged = JudgedDebateState.model_validate(state["investment_debate_state"])
    if plan != judged.judge_decision or plan != judged.current_response:
        raise RiskHandoffError("经理裁决与讨论快照不一致")
    # metrics 不保存决策正文。合并后重用经理交付规则，核对任务、角色和最后一次校验。
    degraded = metrics.get("fallback_attempt") is not None
    decision = None if degraded else ResearchManagerOutput.model_validate_json(plan)
    run = ManagerRun.model_validate({**metrics, "decision": decision})
    if (metrics.get("final_success") is not run.final_success
            or not run.can_deliver(state["task_id"], RESEARCH_MANAGER_ID)):
        raise RiskHandoffError("经理任务、角色或裁决校验记录不匹配")

    # 第二阶段的严格 Schema 不接收经理追加的两个字段，创建副本再恢复原始交接视图。
    debate = judged.model_dump(exclude={"judge_decision", "current_response"})
    request = build_research_manager_input({**state, "investment_debate_state": debate})
    if date.fromisoformat(request.analysis_date).isoformat() != request.analysis_date:
        raise RiskHandoffError("分析日期格式无效")
    if metrics.get("delivery_digest") != request.delivery_digest(plan):
        raise RiskHandoffError("缺少经理交接摘要，或标的、日期、材料、裁决已变化")

    return RiskHandoff(materials=RiskMaterials(
        task_id=request.task_id, symbol=request.symbol, analysis_date=request.analysis_date,
        investment_plan=plan, manager_degraded=degraded,
        bull_report=request.bull_report, bear_report=request.bear_report,
        analyst_reports=request.analyst_reports, report_status=request.report_status, checks=request.checks,
        metric_scope=request.metric_scope,
    ))
