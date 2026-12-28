"""图节点把 State 转为 Agent 输入，再把输出整理为局部 State 更新。"""

import logging
from collections.abc import Callable, Mapping

from ..debate.handoff import build_researcher_handoff
from ..schemas.market import MarketAnalystOutput
from ..observability import bind_task_id
from .models import REPORT_FIELDS, AnalystBranchResult
from .node_adapters import AgentNodeAdapter, DEFAULT_NODE_ADAPTERS
from .state import MarketWorkflowState, ResearchWorkflowState
from .errors import classify_node_error
from .updates import (
    StateUpdateError,
    build_market_failure_update,
    build_market_node_update,
    build_research_branch_update,
    build_research_state_failure_update,
)


logger = logging.getLogger(__name__)
MarketAnalystNode = Callable[[Mapping[str, object]], MarketAnalystOutput]


class MarketWorkflowNodes:
    """市场单节点图的节点处理函数。"""

    def __init__(self, market_analyst: MarketAnalystNode) -> None:
        self._market_analyst = market_analyst

    @staticmethod
    def start(state: MarketWorkflowState) -> dict[str, object]:
        return {"node_status": {"start": "completed"}}

    def market_analyst(self, state: MarketWorkflowState) -> dict[str, object]:
        try:
            with bind_task_id(state["task_id"]):
                output = MarketAnalystOutput.model_validate(self._market_analyst(state))
            if not output.report.strip():
                raise ValueError("market_analyst 节点必须返回非空报告文本")
            return build_market_node_update(
                report=output.report,
                tool_call_records=[record.model_dump(mode="json") for record in output.tool_call_records],
                report_checks=output.report_checks,
                report_attempts=[attempt.model_dump(mode="json") for attempt in output.report_attempts],
            )
        except Exception as exc:
            classified = classify_node_error(exc)
            if classified.category == "unexpected_error":
                logger.exception("Unexpected research market node failure task_id=%s", state["task_id"])
            attempts = [attempt.model_dump(mode="json") for attempt in getattr(exc, "attempts", [])]
            records = [record.model_dump(mode="json") for record in getattr(exc, "tool_call_records", [])]
            return build_market_failure_update(
                error=classified.summary,
                error_stage=classified.stage,
                error_category=classified.category,
                retryable=classified.retryable,
                tool_call_records=records,
                report_attempts=attempts,
            )

    @staticmethod
    def end(state: MarketWorkflowState) -> dict[str, object]:
        return {"node_status": {"end": "completed"}}


class ResearchWorkflowNodes:
    """并行图的任务隔离、分支失败处理及汇合检查。"""

    def __init__(
        self,
        analysts: Mapping[str, Callable],
        enabled_analysts: tuple[str, ...],
        node_adapters: Mapping[str, AgentNodeAdapter] | None = None,
        opening_nodes: tuple[str, ...] = (),
    ) -> None:
        self._analysts = dict(analysts)
        self._enabled = enabled_analysts
        self._opening_nodes = opening_nodes
        self._node_adapters = dict(node_adapters or DEFAULT_NODE_ADAPTERS)

    def start(self, state: ResearchWorkflowState) -> dict[str, object]:
        statuses = {"start": "completed"}
        for name in self._enabled:
            statuses[name] = "running"
        return {"node_status": statuses}

    def make_analyst(self, name: str) -> Callable:
        def run(state: ResearchWorkflowState) -> dict[str, object]:
            try:
                with bind_task_id(state["task_id"]):
                    branch = self._run_agent(name, state)
                if not branch.report.strip():
                    raise ValueError(f"{name} 必须返回非空报告")
                branch.node_id = name
                branch.agent_id = self._agent_id(name)
                return build_research_branch_update(name, branch)
            except StateUpdateError as exc:
                branch = self._failure(name, exc)
                branch.agent_id = self._agent_id(name)
                logger.error(
                    "Unable to prepare research State update task_id=%s node_id=%s",
                    state["task_id"],
                    name,
                )
                return build_research_state_failure_update(
                    name,
                    branch.error or str(exc),
                    agent_id=self._agent_id(name),
                )
            except Exception as exc:
                branch = self._failure(name, exc)
                branch.node_id = name
                branch.agent_id = self._agent_id(name)
                try:
                    return build_research_branch_update(name, branch)
                except StateUpdateError as update_error:
                    failed = self._failure(name, update_error)
                    return build_research_state_failure_update(
                        name,
                        failed.error or str(update_error),
                        agent_id=self._agent_id(name),
                    )

        return run

    def _run_agent(self, name: str, state: ResearchWorkflowState) -> AnalystBranchResult:
        """按注册适配器构造 Agent 输入、校验输出并整理分支结果。"""

        try:
            adapter = self._node_adapters[name]
        except KeyError as exc:
            raise ValueError(f"没有为 Agent {name} 注册研究节点适配器") from exc
        candidate = adapter.build_input(state)
        parsed_input = adapter.input_schema.model_validate(candidate)
        agent_input = adapter.prepare_agent_input(parsed_input)
        raw_output = self._analysts[name](agent_input)
        output = adapter.output_schema.model_validate(raw_output)
        return adapter.build_branch_result(output, state)

    def _failure(self, name: str, exc: Exception) -> AnalystBranchResult:
        classified = classify_node_error(exc)
        if classified.category == "unexpected_error":
            logger.exception("Unexpected research branch failure: %s", name)
        evidence = getattr(exc, "evidence", None)
        evidence_data = None
        if evidence is not None:
            evidence_data = evidence.model_dump(mode="json")
        return AnalystBranchResult(
            status="failed",
            error=classified.summary,
            evidence=evidence_data,
            tool_call_records=getattr(exc, "tool_call_records", []),
            report_attempts=getattr(exc, "attempts", []),
            node_id=name,
            agent_id=self._agent_id(name),
            error_stage=classified.stage,
            error_category=classified.category,
            retryable=classified.retryable,
        )

    def _agent_id(self, name: str) -> str:
        adapter = self._node_adapters.get(name)
        return adapter.agent_id if adapter else f"research_{name}"

    def join(self, state: ResearchWorkflowState) -> dict[str, object]:
        if any(name not in state["branch_results"] for name in self._enabled):
            raise RuntimeError("启用分支尚未全部返回，不能汇合")
        handoff = build_researcher_handoff(state)
        statuses = {"join": "completed"}
        for name in self._opening_nodes:
            statuses[name] = "running" if handoff["reports"] else "skipped"
        return {"node_status": statuses, "researcher_handoff": handoff}

    @staticmethod
    def end(state: ResearchWorkflowState) -> dict[str, object]:
        return {"node_status": {"end": "completed"}}
