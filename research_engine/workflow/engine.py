"""Engine 准备 State、执行编译图并整理结果，不负责创建 Agent。"""

from collections.abc import Callable, Mapping
from uuid import uuid4

from ..debate.opening import OPENING_NODES
from ..risk.serial import RISK_NODES
from .builder import MarketWorkflowBuilder, ResearchWorkflowBuilder
from .models import (
    REPORT_FIELDS,
    AnalystBranchResult,
    MarketResearchRequest,
    MarketResearchResult,
    OpeningResearchResult,
    ManagedResearchResult,
    ResearchRequest,
    ResearchResult,
    RiskResearchResult,
)
from .nodes import MarketAnalystNode
from .node_adapters import AgentNodeAdapter
from .execution import execute_graph
from .state import build_initial_state, build_research_initial_state


class MarketWorkflowEngine:
    """准备初始 State、调用研究图并整理独立结果。"""

    def __init__(
        self,
        *,
        market_analyst: MarketAnalystNode,
        model_settings: dict | None = None,
    ) -> None:
        self._market_analyst = market_analyst
        self._model_settings = model_settings or {}

    def run(
        self,
        request: MarketResearchRequest | Mapping[str, object],
        *,
        task_id: str | None = None,
        on_progress: Callable[[dict[str, str]], None] | None = None,
    ) -> MarketResearchResult:
        parsed_request = MarketResearchRequest.model_validate(request)
        initial_state = build_initial_state(
            parsed_request,
            task_id=task_id or str(uuid4()),
        )
        builder = MarketWorkflowBuilder(self._market_analyst)
        graph = builder.build()
        final_state = execute_graph(
            graph,
            initial_state,
            task_id=initial_state["task_id"],
            on_progress=on_progress,
        )

        report = str(final_state.get("market_report") or "")
        error_detail = final_state.get("market_error")
        status = (
            "completed"
            if report.strip() and final_state["node_status"].get("market_analyst") == "completed"
            else "failed"
        )
        return MarketResearchResult(
            task_id=initial_state["task_id"],
            status=status,
            symbol=initial_state["symbol"],
            analysis_date=initial_state["analysis_date"],
            reports={"market_report": report},
            tool_call_records=final_state["tool_call_records"],
            node_status=final_state["node_status"],
            model_settings=self._model_settings,
            report_checks=final_state["report_checks"],
            report_attempts=final_state["report_attempts"],
            error=(error_detail or {}).get("summary"),
            error_detail=error_detail,
        )


class ResearchWorkflowEngine:
    def __init__(
        self,
        *,
        analysts: Mapping[str, Callable],
        model_settings: dict | None = None,
        node_adapters: Mapping[str, AgentNodeAdapter] | None = None,
        researchers: Mapping[str, Callable] | None = None,
        manager: Callable | None = None,
        risk_analysts: Mapping[str, Callable] | None = None,
        risk_self_debate: Callable | None = None,
        risk_manager: Callable | None = None,
        final_brief: Callable | None = None,
    ) -> None:
        self._analysts = dict(analysts)
        self._model_settings = model_settings or {}
        self._node_adapters = node_adapters
        self._researchers = researchers
        self._manager = manager
        self._risk_analysts = risk_analysts
        self._risk_self_debate = risk_self_debate
        self._risk_manager = risk_manager
        self._final_brief = final_brief

    def run(
        self,
        request: ResearchRequest | Mapping[str, object],
        *,
        task_id: str | None = None,
        on_progress: Callable[[dict[str, str]], None] | None = None,
    ) -> ResearchResult:
        parsed_request = ResearchRequest.model_validate(request)
        builder = ResearchWorkflowBuilder(
            analysts=self._analysts,
            enabled_analysts=parsed_request.enabled_analysts,
            node_adapters=self._node_adapters,
            researchers=self._researchers,
            manager=self._manager,
            risk_analysts=self._risk_analysts,
            risk_self_debate=self._risk_self_debate,
            risk_manager=self._risk_manager,
            final_brief=self._final_brief,
        )
        graph = builder.build()
        initial_state = build_research_initial_state(
            parsed_request,
            task_id=task_id or str(uuid4()),
        )
        final_state = execute_graph(
            graph,
            initial_state,
            task_id=initial_state["task_id"],
            on_progress=on_progress,
        )

        branches = {}
        for name in parsed_request.enabled_analysts:
            raw_branch = final_state["branch_results"][name]
            branches[name] = AnalystBranchResult.model_validate(raw_branch)

        completed = sum(branch.status == "completed" for branch in branches.values())
        if completed == len(branches):
            status = "completed"
        elif completed:
            status = "partial"
        else:
            status = "failed"

        reports = {}
        errors = {}
        model_settings = {}
        for name, branch in branches.items():
            report_field = REPORT_FIELDS[name]
            reports[report_field] = branch.report
            if branch.error:
                errors[name] = branch.error
            if name in self._model_settings:
                model_settings[name] = self._model_settings[name]

        result_type = ResearchResult
        opening = {}
        if self._researchers is not None:
            result_type = OpeningResearchResult
            if "reflection" in self._model_settings:
                model_settings["reflection"] = self._model_settings["reflection"]
            opening["investment_debate_state"] = final_state["investment_debate_state"]
            debate_state = final_state["investment_debate_state"] or {}
            failed_turns = {
                turn["speaker"]: turn
                for turn in debate_state.get("turn_history", [])
                if turn["status"] == "failed"
            }
            for name in OPENING_NODES:
                speaker = name.removesuffix("_researcher")
                for suffix in ("turn", "prompt_snapshot_id", "model_attempt"):
                    key = f"{speaker}_{suffix}"
                    opening[key] = final_state[key]
                if name in self._model_settings:
                    model_settings[name] = self._model_settings[name]
                if final_state["node_status"][name] == "failed":
                    turn = opening[f"{speaker}_turn"]
                    errors[name] = failed_turns.get(speaker, turn).get("error_summary")
                    # 第一阶段已有成果，不能把单方或双方失败误记成整条任务成功。
                    status = "partial"
                elif final_state["node_status"][name] == "completed":
                    reports[f"{speaker}_report"] = final_state[f"{speaker}_report"]
                    if speaker in failed_turns:
                        errors[name] = failed_turns[speaker]["error_summary"]
                        status = "partial"

        if self._manager is not None:
            result_type = ManagedResearchResult
            metrics = final_state["manager_metrics"]
            opening["manager_metrics"] = metrics
            opening["investment_plan"] = final_state["investment_plan"]
            if "research_manager" in self._model_settings:
                model_settings["research_manager"] = self._model_settings["research_manager"]
            if metrics["status"] in ("blocked", "failed"):
                errors["research_manager"] = metrics["error"]
                status = "partial" if completed else "failed"

        if self._risk_analysts is not None:
            result_type = RiskResearchResult
            risk = final_state["risk_metrics"]
            opening["risk_metrics"] = risk
            opening["risk_debate_state"] = final_state["risk_debate_state"]
            if "risk_self_debate" in self._model_settings:
                model_settings["risk_self_debate"] = self._model_settings["risk_self_debate"]
            for name in RISK_NODES:
                field = name.removesuffix("_analyst") + "_opinion"
                if final_state[field]:
                    reports[field] = final_state[field]
                if name in self._model_settings:
                    model_settings[name] = self._model_settings[name]
            if risk["status"] != "completed":
                failed = risk["turns"][-1]["node"] if risk["turns"] else "risk_handoff"
                errors[failed] = risk["error"]
                status = "partial" if completed else "failed"
            if self._risk_manager is not None:
                reports["risk_assessment"] = final_state["risk_assessment"]
                opening["risk_assessment_status"] = final_state["risk_assessment_status"]
                opening["risk_assessment_error"] = final_state["risk_assessment_error"]
                opening["risk_assessment_metrics"] = final_state["risk_assessment_metrics"]
                opening["final_trade_decision"] = final_state["final_trade_decision"]
                if "risk_manager" in self._model_settings:
                    model_settings["risk_manager"] = self._model_settings["risk_manager"]
                if final_state["node_status"].get("risk_assessment") == "failed":
                    errors["risk_assessment"] = final_state["risk_assessment_error"] or "风险评估节点失败"
                    status = "partial" if completed else "failed"
            if self._final_brief is not None:
                opening["trader_investment_plan"] = final_state["trader_investment_plan"]
                opening["final_brief_metrics"] = final_state["final_brief_metrics"]
                opening["final_brief_error"] = final_state["final_brief_error"]
                if final_state["node_status"].get("final_brief") == "failed":
                    errors["final_brief"] = final_state["final_brief_error"] or "研究整合员节点失败"
                    status = "partial" if completed else "failed"

        return result_type(
            task_id=initial_state["task_id"],
            status=status,
            symbol=parsed_request.symbol,
            analysis_date=parsed_request.analysis_date,
            enabled_analysts=parsed_request.enabled_analysts,
            branch_results=branches,
            reports=reports,
            node_status=final_state["node_status"],
            errors=errors,
            model_settings=model_settings,
            **opening,
        )
