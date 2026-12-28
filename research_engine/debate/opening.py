"""首轮按交接材料分流，双方独立发言，汇合后按固定顺序写入共同历史。"""

from collections.abc import Callable
import logging

from ..workflow.errors import classify_node_error
from ..schemas.common import MarketReportAttempt
from ..workflow.state import ResearchWorkflowState
from .bear_node import run_bear_researcher_node, run_bear_sequential_node
from .bull_node import run_bull_researcher_node, run_bull_sequential_node
from .state import (
    DebateParticipantResult,
    DebateState,
    Stance,
    complete_parallel_opening,
    create_debate_state,
    record_sequential_turn,
)


logger = logging.getLogger(__name__)
OPENING_NODES = ("bull_researcher", "bear_researcher")
SEQUENTIAL_NODES = ("bull_researcher_sequential", "bear_researcher_sequential")


_SAFE_RESEARCHER_FAILURES = {
    "新闻缺失不能断言事件未发生": "缺少新闻证据，发言却断言事件未发生",
    "经营现金流金额与本期快照不符": "经营现金流金额与本期快照不符",
    "归母净利润金额与本期快照不符": "归母净利润金额与本期快照不符",
    "经营现金流与净利润比较方向错误": "经营现金流与净利润比较方向错误",
    "乐观研究员模型拒绝生成研究报告": "模型拒答",
    "乐观研究员没有工具绑定，模型响应不能包含工具调用": "模型返回了工具调用请求，但研究员未配置工具",
    "乐观研究员模型没有生成报告正文": "模型响应没有报告正文",
    "审慎研究员模型拒绝生成研究报告": "模型拒答",
    "审慎研究员没有工具绑定，模型响应不能包含工具调用": "模型返回了工具调用请求，但研究员未配置工具",
    "审慎研究员模型没有生成报告正文": "模型响应没有报告正文",
}


def _failed_attempt(exc: Exception) -> dict | None:
    attempt = getattr(exc, "model_attempt", None)
    return attempt.model_dump(mode="json") if isinstance(attempt, MarketReportAttempt) else None


def _safe_researcher_failure_summary(exc: Exception, error, phase: str) -> str:
    """只向任务记录写入已知安全原因，不持久化异常中可能包含的输入原文。"""

    reason = _SAFE_RESEARCHER_FAILURES.get(str(exc))
    if reason:
        return f"{phase}失败：{reason}"
    return f"{phase}失败（{error.stage}，{error.category}）"


def route_opening(state: ResearchWorkflowState) -> list[str]:
    """LangGraph 将同一列表中的两个目标安排在同一执行步。"""
    handoff = state["researcher_handoff"]
    if handoff is None:
        raise ValueError("首轮路由需要先完成分析师汇合")
    return list(OPENING_NODES) if handoff["reports"] else ["end"]


def route_after_opening(state: ResearchWorkflowState) -> list[str]:
    """首轮汇合后，只在轮数上限大于一轮时调度下一位。"""

    debate = DebateState.model_validate(state["investment_debate_state"])
    if debate.status != "running":
        return ["end"]
    return [f"{debate.next_speakers[0]}_researcher_sequential"]


def route_after_sequential(state: ResearchWorkflowState) -> list[str]:
    """每次轮流发言汇合后，根据讨论状态调度下一个角色或结束。"""

    debate = DebateState.model_validate(state["investment_debate_state"])
    if debate.status != "running":
        return ["end"]
    return [f"{debate.next_speakers[0]}_researcher_sequential"]


def make_opening_node(name: str, agent: Callable) -> Callable:
    """复用单人节点。任一方失败也返回结构化发言，让另一方完成。"""
    speaker: Stance
    if name == "bull_researcher":
        speaker, run = "bull", run_bull_researcher_node
    elif name == "bear_researcher":
        speaker, run = "bear", run_bear_researcher_node
    else:
        raise ValueError(f"未知研究员节点 {name}")

    def opening_node(state: ResearchWorkflowState) -> dict:
        try:
            update = run(state, agent=agent)
        except Exception as exc:
            error = classify_node_error(exc)
            logger.warning(
                "研究员首轮失败 task_id=%s node=%s category=%s type=%s",
                state["task_id"], name, error.category, type(exc).__name__,
            )
            turn = DebateParticipantResult(
                speaker=speaker,
                status="failed",
                model_attempt=_failed_attempt(exc),
                error_stage=error.stage,
                error_category=error.category,
                # 异常摘要可能含输入原文，任务记录只保存阶段和类别等安全诊断信息。
                error_summary=_safe_researcher_failure_summary(exc, error, "首轮发言"),
                retryable=error.retryable,
            )
            return {
                f"{speaker}_turn": turn.model_dump(mode="json"),
                f"{speaker}_model_attempt": turn.model_attempt,
                "node_status": {name: "failed"},
            }
        return {**update, "node_status": {name: "completed"}}

    return opening_node


def make_sequential_node(name: str, agent: Callable) -> Callable:
    """创建单方轮流发言节点，失败时仍交付结构化结果供状态机收录。"""

    if name == "bull_researcher_sequential":
        speaker, run = "bull", run_bull_sequential_node
    elif name == "bear_researcher_sequential":
        speaker, run = "bear", run_bear_sequential_node
    else:
        raise ValueError(f"未知轮流研究员节点 {name}")

    def sequential_node(state: ResearchWorkflowState) -> dict:
        try:
            update = run(state, agent=agent)
        except Exception as exc:
            error = classify_node_error(exc)
            logger.warning(
                "研究员轮流发言失败 task_id=%s node=%s category=%s type=%s",
                state["task_id"], name, error.category, type(exc).__name__,
            )
            turn = DebateParticipantResult(
                speaker=speaker,
                status="failed",
                model_attempt=_failed_attempt(exc),
                error_stage=error.stage,
                error_category=error.category,
                error_summary=_safe_researcher_failure_summary(exc, error, "轮流发言"),
                retryable=error.retryable,
            )
            return {
                "pending_debate_turn": turn.model_dump(mode="json"),
                "node_status": {name: "failed"},
            }
        return {**update, "node_status": {name: "completed"}}

    return sequential_node


def merge_opening(state: ResearchWorkflowState) -> dict:
    """等两方都提交结果，再由这一个节点写入共同历史。"""
    handoff = state["researcher_handoff"]
    if not handoff or not handoff["reports"]:
        raise ValueError("没有首轮材料，不能生成讨论历史")
    if state["investment_debate_state"] is not None:
        raise ValueError("首轮已经汇合，不能重复写入讨论历史")

    bull = DebateParticipantResult.model_validate(state["bull_turn"])
    bear = DebateParticipantResult.model_validate(state["bear_turn"])
    if (bull.speaker, bear.speaker) != ("bull", "bear"):
        raise ValueError("首轮发言人与对应的 State 字段不一致")
    for turn in (bull, bear):
        if turn.status == "completed" and not handoff["reports"].keys() <= turn.input_snapshot.keys():
            raise ValueError("首轮成功发言的输入快照缺少交接报告")

    # 首轮双方已经返回，汇合只登记历史和下一位发言者。
    initial = create_debate_state(
        max_rounds=state["debate_max_rounds"],
        shared_reports=handoff["reports"],
    )
    debate = complete_parallel_opening(initial, (bull, bear))
    return {
        "investment_debate_state": debate.model_dump(mode="json"),
        # 汇合节点完成表示历史已整理，讨论成败单独看 debate.status。
        "node_status": {"merge_opening": "completed"},
    }


def merge_sequential(state: ResearchWorkflowState) -> dict:
    """将本次单方发言写入讨论历史，并推进有限轮次状态机。"""

    debate = DebateState.model_validate(state["investment_debate_state"])
    result = DebateParticipantResult.model_validate(state["pending_debate_turn"])
    updated = record_sequential_turn(debate, result)
    update = {
        "investment_debate_state": updated.model_dump(mode="json"),
        "pending_debate_turn": None,
        "node_status": {"merge_sequential": "completed"},
    }
    # 个人 turn 保留首轮快照。只有成功登记的发言才能替换该方最新报告。
    if result.status == "completed":
        update[f"{result.speaker}_report"] = result.output_text
    return update
