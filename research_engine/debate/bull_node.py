"""把并行取证 State 适配成乐观研究员的一次首轮发言。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..agents.bull_researcher import BullResearcherAgent
from ..observability import bind_task_id
from ..schemas.researcher import BullResearcherInput
from .handoff import build_opening_input, build_sequential_input


def build_bull_researcher_input(state: Mapping[str, Any]) -> BullResearcherInput:
    return build_opening_input(state, BullResearcherInput)


def run_bull_researcher_node(
    state: Mapping[str, Any],
    *,
    agent: BullResearcherAgent,
) -> dict[str, Any]:
    """执行一次乐观方发言并返回角色报告字段及可审计记录。"""

    with bind_task_id(str(state.get("task_id") or "")):
        result = agent(build_bull_researcher_input(state))
    return {
        "bull_report": result.bull_report,
        "bull_turn": result.turn.model_dump(mode="json"),
        "bull_prompt_snapshot_id": result.prompt_snapshot_id,
        "bull_model_attempt": result.model_attempt.model_dump(mode="json"),
    }


def run_bull_sequential_node(
    state: Mapping[str, Any],
    *,
    agent: BullResearcherAgent,
) -> dict[str, Any]:
    """执行乐观方后续一轮，并把单次结果交给讨论汇合节点。"""

    with bind_task_id(str(state.get("task_id") or "")):
        result = agent(build_sequential_input(state, BullResearcherInput, "bull"))
    return {"pending_debate_turn": result.turn.model_dump(mode="json")}
