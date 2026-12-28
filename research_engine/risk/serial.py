"""第四阶段串行调度。三位角色共享一次材料交接，按顺序轮流写入风险讨论。"""

from collections.abc import Callable, Mapping
from time import perf_counter

from langgraph.graph import StateGraph

from ..agents.risk_review import risk_attempt
from ..reports.writer import ReportDraftError
from ..workflow.state import ResearchWorkflowState
from .handoff import RiskHandoff, RiskHandoffError, build_risk_handoff
from .neutral_node import make_neutral_node
from .risky_node import make_risky_node
from .safe_node import make_safe_node
from .self_debate_node import make_self_debate_node
from .state import RISK_NODES, RISK_ROUNDS, SELF_DEBATE_NODE, SPEAKERS, RiskDebateState


_BUILDERS = {
    "risky_analyst": make_risky_node,
    "safe_analyst": make_safe_node,
    "neutral_analyst": make_neutral_node,
}


def prepare_risk(state: ResearchWorkflowState) -> dict:
    mode = state.get("risk_mode", "serial")
    if mode == "self_debate":
        metrics = {
            "mode": mode, "max_rounds": None, "scheduled_count": 0,
            "completed_rounds": None, "valid_opinions": 0, "turns": [],
            "status": "running", "error": None, "degraded": False,
        }
    else:
        metrics = {
            "mode": "serial", "max_rounds": RISK_ROUNDS[state["research_depth"]],
            "scheduled_count": 0, "completed_rounds": 0, "valid_opinions": 0,
            "turns": [], "status": "running", "error": None, "degraded": False,
        }
    if mode not in {"serial", "self_debate"}:
        metrics.update(mode=mode, status="blocked", error="未知的风险讨论模式")
        return {"risk_metrics": metrics, "node_status": {
            "risk_handoff": "blocked", SELF_DEBATE_NODE: "skipped",
            **dict.fromkeys(RISK_NODES, "skipped"),
        }}
    try:
        handoff = build_risk_handoff(state)
    except RiskHandoffError as exc:
        metrics.update(status="blocked", error=str(exc))
        return {"risk_metrics": metrics, "node_status": {
            "risk_handoff": "blocked", SELF_DEBATE_NODE: "skipped",
            **dict.fromkeys(RISK_NODES, "skipped"),
        }}
    if mode == "self_debate":
        statuses = {"risk_handoff": "completed", SELF_DEBATE_NODE: "running",
                    **dict.fromkeys(RISK_NODES, "skipped")}
    else:
        statuses = {"risk_handoff": "completed", SELF_DEBATE_NODE: "skipped",
                    **dict.fromkeys(RISK_NODES, "pending"), RISK_NODES[0]: "running"}
    return {
        "risk_materials": handoff.materials.model_dump(mode="json"),
        "risk_debate_state": handoff.risk_debate_state.model_dump(mode="json"),
        "risk_metrics": metrics,
        "node_status": statuses,
    }


def next_risk_node(metrics: dict) -> str:
    if metrics["status"] != "running":
        return "end"
    scheduled = metrics["scheduled_count"]
    if scheduled >= metrics["max_rounds"] * len(RISK_NODES):
        return "end"
    return RISK_NODES[scheduled % len(RISK_NODES)]


def route_risk(state: ResearchWorkflowState) -> str:
    if state["risk_metrics"].get("mode") != "serial":
        return "end"
    return next_risk_node(state["risk_metrics"])


def route_risk_entry(state: ResearchWorkflowState) -> str:
    """风险入口先看当前模式，再决定进入串行首位或单节点。"""
    metrics = state["risk_metrics"]
    if metrics.get("status") != "running":
        return "end"
    if metrics.get("mode") == "self_debate":
        return SELF_DEBATE_NODE
    if metrics.get("mode") == "serial":
        return RISK_NODES[0]
    return "end"


def route_to_assessment(state: ResearchWorkflowState, terminal: str) -> str:
    """只有有效运行已结束时才调用风险评估师。交接阻断仍结束整段风险分支。"""
    metrics = state["risk_metrics"]
    if metrics.get("status") in {"completed", "failed"}:
        return terminal
    return "end"


def route_after_risk_handoff(
    state: ResearchWorkflowState,
    *,
    assessment_terminal: str,
    blocked_terminal: str = "end",
) -> str:
    """风险交接有效时进入风险讨论，讨论结束后评估；交接阻断可降级交付。"""

    entry = route_risk_entry(state)
    if entry != "end":
        return entry
    status = state["risk_metrics"].get("status")
    if status in {"completed", "failed"}:
        return assessment_terminal
    if status == "blocked":
        return blocked_terminal
    return "end"


def make_risk_turn(name: str, agent: Callable) -> Callable:
    """本轮失败时下一个角色缺少必要输入，停止调度并保留已有观点。"""
    node = _BUILDERS[name](agent)
    role = name.removesuffix("_analyst")

    def execute(state: ResearchWorkflowState) -> dict:
        started = perf_counter()
        metrics = dict(state["risk_metrics"])
        number = metrics["scheduled_count"]
        turn = {"node": name, "round": number // len(RISK_NODES) + 1, "number": number + 1}
        updates = {}
        statuses = {}
        try:
            request = RiskHandoff(materials=state["risk_materials"], risk_debate_state=state["risk_debate_state"])
            if next_risk_node(metrics) != name or request.risk_debate_state.count != number:
                raise RiskHandoffError("调度位置与有效发言记录不一致")
            result = node(request)
        except Exception as exc:
            if isinstance(exc, ReportDraftError):
                turn["model_attempt"] = risk_attempt(exc.attempts).model_dump(mode="json")
                if len(exc.attempts) > 1 and metrics["completed_rounds"]:
                    # 保留逐次诊断，只将最后一轮完整的三份意见写回交付字段。
                    delivered = RiskDebateState()
                    last_complete = metrics["completed_rounds"] * len(RISK_NODES)
                    for entry in metrics["turns"][:last_complete]:
                        speaker = SPEAKERS[(entry["number"] - 1) % len(SPEAKERS)]
                        opinion = entry["output_text"]
                        delivered = delivered.append(speaker, opinion)
                        updates[f"{speaker.lower()}_opinion"] = opinion
                    updates["risk_debate_state"] = delivered.model_dump(mode="json")
                    metrics.update(degraded=True, delivered_round=metrics["completed_rounds"])
            error = f"第{turn['round']}轮 {name} 发言失败（{type(exc).__name__}）"
            if metrics.get("delivered_round"):
                error += f"，已保留第{metrics['delivered_round']}轮完整观点"
            turn.update(status="failed", error=error)
            metrics.update(status="failed", error=error)
            statuses[name] = "failed"
            for other in RISK_NODES:
                if state["node_status"].get(other) == "pending":
                    statuses[other] = "skipped"
        else:
            turn.update(status="completed", output_text=result[f"{role}_opinion"],
                        **result.pop(f"{role}_metrics"))
            updates.update(result)
            statuses[name] = "completed"
            metrics["completed_rounds"] = result["risk_debate_state"]["count"] // len(RISK_NODES)
            metrics["valid_opinions"] = result["risk_debate_state"]["count"]
        turn["duration_ms"] = round((perf_counter() - started) * 1000)
        metrics["turns"] = [*metrics["turns"], turn]
        metrics["scheduled_count"] = number + 1
        if metrics["status"] == "running":
            following = next_risk_node(metrics)
            if following == "end":
                metrics["status"] = "completed"
            else:
                statuses[following] = "running"
        return {**updates, "node_status": statuses, "risk_metrics": metrics}

    return execute


def add_serial_risk_nodes(graph: StateGraph, agents: Mapping[str, Callable]) -> None:
    """主图和归档回放共用相同的风险节点和边，由调用方连接入口及 end。"""
    graph.add_node("risk_handoff", prepare_risk)
    graph.add_conditional_edges("risk_handoff", route_risk, [RISK_NODES[0], "end"])
    for index, name in enumerate(RISK_NODES):
        graph.add_node(name, make_risk_turn(name, agents[name]))
        following = RISK_NODES[(index + 1) % len(RISK_NODES)]
        graph.add_conditional_edges(name, route_risk, [following, "end"])


def add_risk_nodes(
    graph: StateGraph,
    agents: Mapping[str, Callable],
    self_debate_agent: Callable,
    *,
    terminal: str = "end",
    blocked_terminal: str = "end",
) -> None:
    """主图同时登记串行和单节点路径，由运行时 mode 选择其一。"""
    graph.add_node("risk_handoff", prepare_risk)
    graph.add_node(SELF_DEBATE_NODE, make_self_debate_node(self_debate_agent))
    graph.add_conditional_edges(
        "risk_handoff",
        lambda state: route_after_risk_handoff(
            state,
            assessment_terminal=terminal,
            blocked_terminal=blocked_terminal,
        ),
        list(dict.fromkeys((RISK_NODES[0], SELF_DEBATE_NODE, "end", terminal, blocked_terminal))),
    )
    if terminal != "end":
        graph.add_conditional_edges(
            SELF_DEBATE_NODE, lambda _state: terminal, [terminal],
        )
    else:
        graph.add_edge(SELF_DEBATE_NODE, "end")
    for index, name in enumerate(RISK_NODES):
        graph.add_node(name, make_risk_turn(name, agents[name]))
        following = RISK_NODES[(index + 1) % len(RISK_NODES)]
        destinations = [following, "end"] if terminal == "end" else [following, terminal]
        graph.add_conditional_edges(
            name, lambda state, stop=terminal: route_to_assessment(state, stop)
            if route_risk(state) == "end" else route_risk(state),
            destinations,
        )
