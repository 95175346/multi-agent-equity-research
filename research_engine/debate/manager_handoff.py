"""第二阶段结束后，核对讨论与取证快照，只交付可供研究经理裁决的材料。"""

from __future__ import annotations

import json
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..reports.metric_scope import build_metric_scope
from ..schemas.researcher import ResearchReportField
from ..workflow.state import ResearchWorkflowState
from ..reports.evidence_checks import EvidenceChecks
from .handoff import ReportStatus, build_evidence_checks, build_researcher_handoff
from .state import DebateState, DebateTurn, max_rounds_for_depth


class ResearchManagerInput(BaseModel):
    """最新观点用于对照，完整历史用于回看分歧。报告正文按字段名共享。"""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    task_id: str = Field(pattern=r"\S")
    symbol: str = Field(pattern=r"^[0-9]{6}$")
    analysis_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    bull_report: str
    bear_report: str
    turn_history: tuple[DebateTurn, ...]
    metric_scope: str = ""
    analyst_reports: dict[ResearchReportField, str]
    report_status: dict[ResearchReportField, ReportStatus]
    checks: EvidenceChecks = Field(default_factory=EvidenceChecks)

    def delivery_digest(self, plan: str) -> str:
        """绑定本次交给经理的材料与交付正文，不在指标中重复存储整份报告。"""
        payload = {"input": self.model_dump(mode="json"), "plan": plan}
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return sha256(encoded.encode("utf-8")).hexdigest()


class ManagerHandoffError(ValueError):
    """区分没有启动条件和讨论异常，供后续节点记录，不把报告原文写进错误。"""

    def __init__(self, reason: str, *, status: Literal["skipped", "blocked"] = "blocked"):
        self.status = status
        super().__init__(reason)


def build_research_manager_input(state: ResearchWorkflowState) -> ResearchManagerInput:
    """只读取汇合节点已经提交的结果，不修改 State，也不补跑任何上游角色。"""

    handoff = state["researcher_handoff"]
    if handoff is None:
        raise ManagerHandoffError("分析师尚未汇合", status="skipped")
    if not handoff["reports"]:
        raise ManagerHandoffError("没有可用的分析师报告", status="skipped")
    if state["investment_debate_state"] is None:
        raise ManagerHandoffError("多空讨论尚未启动", status="skipped")

    # 先查讨论状态。后续发言失败时，顶层仍可能同时保留两份非空的旧报告。
    try:
        debate = DebateState.model_validate(state["investment_debate_state"])
    except ValueError:
        raise ManagerHandoffError("讨论状态、历史序号或报告引用无效") from None
    turns = debate.turn_history
    if debate.status != "completed":
        failures = [
            f"第{turn.round_number}轮 {turn.speaker}（序号{turn.sequence_number}）"
            for turn in turns if turn.status == "failed"
        ]
        detail = "、".join(failures) or debate.stop_reason or "尚未完成全部轮次"
        raise ManagerHandoffError(f"讨论状态 {debate.status}：{detail}")

    rounds = max_rounds_for_depth(state["research_depth"])
    if (debate.phase != "finished" or state["pending_debate_turn"] is not None
            or debate.stop_reason is not None
            or not (state["debate_max_rounds"] == debate.max_rounds == debate.round_number == rounds)
            or len(turns) != 2 * rounds):
        raise ManagerHandoffError("讨论结束状态、发言条数与任务深度不一致")

    # 与本任务启用的正式分支核对，防止把别的任务或未启用分支的正文交给经理。
    if handoff != build_researcher_handoff(state) or debate.shared_reports != handoff["reports"]:
        raise ManagerHandoffError("讨论材料与分析师汇合快照不一致")

    for index, turn in enumerate(turns):
        expected = ("bull", "bear")[index % 2]
        if (turn.round_number != index // 2 + 1 or turn.speaker != expected
                or turn.status != "completed" or not turn.output_text.strip()
                or set(turn.report_refs) != debate.shared_reports.keys()):
            raise ManagerHandoffError(f"第{index + 1}条发言的轮次、角色、正文或材料引用异常")

    # 首轮 bull_turn / bear_turn 不会随轮次更新。顺序通过校验后，末两条才是最终观点。
    bull, bear = turns[-2:]
    if (state["bull_report"], state["bear_report"]) != (bull.output_text, bear.output_text):
        raise ManagerHandoffError("双方最新报告与最后一轮发言不一致")

    return ResearchManagerInput(
        task_id=state["task_id"], symbol=state["symbol"], analysis_date=state["analysis_date"],
        bull_report=bull.output_text, bear_report=bear.output_text,
        turn_history=tuple(turns),
        metric_scope=build_metric_scope(state.get("branch_results")),
        analyst_reports=debate.shared_reports,
        report_status=handoff["report_status"],
        checks=build_evidence_checks(state),
    )
