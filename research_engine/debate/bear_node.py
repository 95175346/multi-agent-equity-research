"""把并行取证 State 适配成审慎研究员的一次首轮发言。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..agents.bear_researcher import BearResearcherAgent
from ..observability import bind_task_id
from ..schemas.researcher import BearResearcherInput
from .handoff import build_opening_input, build_sequential_input


def build_bear_researcher_input(state: Mapping[str, Any]) -> BearResearcherInput:
    return build_opening_input(state, BearResearcherInput)


def run_bear_researcher_node(
    state: Mapping[str, Any],
    *,
    agent: BearResearcherAgent,
) -> dict[str, Any]:
    """执行一次审慎方发言并返回角色报告字段及可审计记录。"""

    with bind_task_id(str(state.get("task_id") or "")):
        result = agent(build_bear_researcher_input(state))
    return {
        "bear_report": result.bear_report,
        "bear_turn": result.turn.model_dump(mode="json"),
        "bear_prompt_snapshot_id": result.prompt_snapshot_id,
        "bear_model_attempt": result.model_attempt.model_dump(mode="json"),
    }


def run_bear_sequential_node(
    state: Mapping[str, Any],
    *,
    agent: BearResearcherAgent,
) -> dict[str, Any]:
    """执行审慎方后续一轮，并把单次结果交给讨论汇合节点。"""

    with bind_task_id(str(state.get("task_id") or "")):
        result = agent(build_sequential_input(state, BearResearcherInput, "bear"))
    return {"pending_debate_turn": result.turn.model_dump(mode="json")}
