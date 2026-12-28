"""Builder 只声明节点、边和并行汇合关系，返回编译后的图。"""

from collections.abc import Callable, Mapping

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from ..debate.opening import (
    OPENING_NODES,
    SEQUENTIAL_NODES,
    make_opening_node,
    make_sequential_node,
    merge_opening,
    merge_sequential,
    route_after_opening,
    route_after_sequential,
    route_opening,
)
from ..risk.serial import RISK_NODES, add_risk_nodes
from ..risk.assessment_node import make_risk_assessment_node
from .final_brief import make_final_brief_node
from .models import REPORT_FIELDS
from .manager import make_manager_node
from .nodes import MarketAnalystNode, MarketWorkflowNodes, ResearchWorkflowNodes
from .node_adapters import AgentNodeAdapter
from .state import MarketWorkflowState, ResearchWorkflowState


class MarketWorkflowBuilder:
    """创建市场分析师的最小图。"""

    def __init__(self, market_analyst: MarketAnalystNode) -> None:
        self._nodes = MarketWorkflowNodes(market_analyst)

    def build(self) -> CompiledStateGraph:
        graph = StateGraph(MarketWorkflowState)

        # 登记节点及其处理函数。
        graph.add_node("start", self._nodes.start)
        graph.add_node("market_analyst", self._nodes.market_analyst)
        graph.add_node("end", self._nodes.end)

        # 声明市场分析师的执行顺序。
        graph.add_edge(START, "start")
        graph.add_edge("start", "market_analyst")
        graph.add_edge("market_analyst", "end")
        graph.add_edge("end", END)

        # 编译后交给 Engine 执行。
        return graph.compile()


class ResearchWorkflowBuilder:
    """按本次启用名单创建分析师分支及汇合屏障。"""

    def __init__(
        self,
        *,
        analysts: Mapping[str, Callable],
        enabled_analysts: tuple[str, ...],
        node_adapters: Mapping[str, AgentNodeAdapter] | None = None,
        researchers: Mapping[str, Callable] | None = None,
        manager: Callable | None = None,
        risk_analysts: Mapping[str, Callable] | None = None,
        risk_self_debate: Callable | None = None,
        risk_manager: Callable | None = None,
        final_brief: Callable | None = None,
    ) -> None:
        self._analysts = dict(analysts)
        self._enabled = enabled_analysts
        self._node_adapters = node_adapters
        self._researchers = dict(researchers or {})
        self._manager = manager
        self._risk_analysts = dict(risk_analysts or {})
        self._risk_self_debate = risk_self_debate
        self._risk_manager = risk_manager
        self._final_brief = final_brief
        if risk_analysts is not None and (
            manager is None or not callable(risk_self_debate)
            or set(risk_analysts) != set(RISK_NODES)
            or not all(callable(agent) for agent in risk_analysts.values())
        ):
            raise ValueError("风险研究需要研究经理、三位风险分析师和单节点自我辩论 Agent")
        if risk_self_debate is not None and risk_analysts is None:
            raise ValueError("单节点自我辩论需要同时装配串行风险路径")
        if risk_manager is not None and risk_analysts is None:
            raise ValueError("风险评估师需要先装配风险研究阶段")
        if final_brief is not None and (manager is None or risk_analysts is None or risk_manager is None):
            raise ValueError("研究整合员需要先装配研究经理、风险研究和风险评估师")
        if manager is not None and (not self._researchers or not callable(manager)):
            raise ValueError("研究经理需要先装配多空研究员和可调用的经理 Agent")
        if researchers is not None and (
            set(researchers) != set(OPENING_NODES)
            or not all(callable(agent) for agent in researchers.values())
        ):
            raise ValueError("并行首轮必须同时装配乐观与审慎研究员")
        if not self._enabled or any(name not in REPORT_FIELDS for name in self._enabled):
            raise ValueError("必须启用至少一个已支持的分析师")
        if len(set(self._enabled)) != len(self._enabled):
            raise ValueError("不能重复启用同一个分析师")
        missing = [name for name in self._enabled if name not in analysts]
        if missing:
            raise ValueError(f"分析师尚未装配：{', '.join(missing)}")

    def build(self) -> CompiledStateGraph:
        nodes = ResearchWorkflowNodes(
            self._analysts,
            self._enabled,
            node_adapters=self._node_adapters,
            opening_nodes=OPENING_NODES if self._researchers else (),
        )
        graph = StateGraph(ResearchWorkflowState)

        # 登记公共节点和本次启用的分析师节点。
        graph.add_node("start", nodes.start)
        graph.add_node("join", nodes.join)
        graph.add_node("end", nodes.end)
        for name in self._enabled:
            analyst_node = nodes.make_analyst(name)
            graph.add_node(name, analyst_node)

        # 从 start 并行进入启用的分支。汇合等待每个分支返回结果，失败结果也计入。
        graph.add_edge(START, "start")
        for name in self._enabled:
            graph.add_edge("start", name)
        graph.add_edge(list(self._enabled), "join")
        if self._researchers:
            for name in OPENING_NODES:
                graph.add_node(name, make_opening_node(name, self._researchers[name]))
            sequential_agents = {
                "bull_researcher_sequential": self._researchers["bull_researcher"],
                "bear_researcher_sequential": self._researchers["bear_researcher"],
            }
            for name, agent in sequential_agents.items():
                graph.add_node(name, make_sequential_node(name, agent))
            # 空材料直接结束。有材料时等待两个分支都返回，再统一写入历史。
            def mark_manager_ready(merge):
                # 最后一轮汇合时发布进度，避免长时间调用模型期间页面一直显示等待。
                def wrapped(state):
                    update = merge(state)
                    if update["investment_debate_state"]["status"] == "completed":
                        update["node_status"]["research_manager"] = "running"
                    return update
                return wrapped if self._manager is not None else merge

            graph.add_node("merge_opening", mark_manager_ready(merge_opening))
            graph.add_node("merge_sequential", mark_manager_ready(merge_sequential))
            # 只替换原路由的终点。未结束的轮次仍按第二阶段原规则交替发言。
            terminal = "end"
            if self._manager is not None:
                terminal = "research_manager"
                graph.add_node(terminal, make_manager_node(self._manager))
                if self._risk_analysts:
                    if self._risk_manager is not None:
                        graph.add_node("risk_assessment", make_risk_assessment_node(self._risk_manager))
                        assessment_terminal = "final_brief" if self._final_brief is not None else "end"
                        if self._final_brief is not None:
                            graph.add_node("final_brief", make_final_brief_node(self._final_brief))
                            graph.add_edge("final_brief", "end")
                        graph.add_edge(terminal, "risk_handoff")
                        add_risk_nodes(graph, self._risk_analysts, self._risk_self_debate,
                                       terminal="risk_assessment",
                                       blocked_terminal="final_brief" if self._final_brief is not None else "end")
                        graph.add_edge("risk_assessment", assessment_terminal)
                    else:
                        add_risk_nodes(graph, self._risk_analysts, self._risk_self_debate)
                        graph.add_edge(terminal, "risk_handoff")
                else:
                    graph.add_edge(terminal, "end")
            opening_paths = {name: name for name in OPENING_NODES}
            debate_paths = {name: name for name in SEQUENTIAL_NODES}
            graph.add_conditional_edges("join", route_opening, {**opening_paths, "end": terminal})
            graph.add_edge(list(OPENING_NODES), "merge_opening")
            graph.add_conditional_edges(
                "merge_opening", route_after_opening, {**debate_paths, "end": terminal}
            )
            for name in SEQUENTIAL_NODES:
                graph.add_edge(name, "merge_sequential")
            graph.add_conditional_edges(
                "merge_sequential", route_after_sequential, {**debate_paths, "end": terminal}
            )
        else:
            graph.add_edge("join", "end")
        graph.add_edge("end", END)

        # 编译后交给 Engine 执行。
        compiled = graph.compile()
        # 全面档还需执行多空轮流发言及其汇合，预留足够的图步数。业务轮数由路由控制。
        return compiled.with_config(recursion_limit=40) if self._risk_analysts else compiled
