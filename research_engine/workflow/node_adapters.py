"""把工作流 State 与注册 Agent 的输入输出契约连接起来。"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ..agents.extension_analysts import ExtensionOutput
from ..schemas.fundamentals import FundamentalsAnalystOutput, FundamentalsRequest
from ..schemas.index_environment import IndexEnvironmentAnalystOutput, IndexEnvironmentRequest
from ..schemas.sector import SectorAnalystOutput, SectorRequest
from ..schemas.news import NewsAnalystOutput, NewsRequest
from ..schemas.social import SocialAnalystOutput, SocialRequest
from ..schemas.market import MarketAnalystOutput
from .models import AnalystBranchResult, MarketAnalystInput
from .state import ResearchWorkflowState


@dataclass(frozen=True)
class AgentNodeAdapter:
    """定义一个 Agent 节点如何从 State 取输入、校验输出并形成分支结果。"""

    node_id: str
    agent_id: str
    input_schema: type
    output_schema: type
    build_input: Callable[[ResearchWorkflowState], Any]
    prepare_agent_input: Callable[[Any], Any]
    build_branch_result: Callable[[Any, ResearchWorkflowState], AnalystBranchResult]


def _market_input(state: ResearchWorkflowState) -> dict[str, Any]:
    return {
        "task_id": state["task_id"],
        "source": state["source"],
        "symbol": state["symbol"],
        "analysis_date": state["analysis_date"],
        "company_name": state["symbol"],
        "market_name": "A股",
        "currency_symbol": "¥",
    }


def _market_branch(output: MarketAnalystOutput, _state: ResearchWorkflowState) -> AnalystBranchResult:
    return AnalystBranchResult(
        status="completed",
        report=output.report,
        tool_call_records=output.tool_call_records,
        report_checks=output.report_checks,
        report_attempts=output.report_attempts,
    )


def _fundamentals_input(state: ResearchWorkflowState) -> dict[str, Any]:
    return {"symbol": state["symbol"], "requested_date": state["analysis_date"]}


def _fundamentals_branch(
    output: FundamentalsAnalystOutput,
    state: ResearchWorkflowState,
) -> AnalystBranchResult:
    if (output.evidence.symbol, output.evidence.requested_date.isoformat()) != (
        state["symbol"], state["analysis_date"],
    ):
        raise ValueError("基本面输出证据与本次任务不一致")
    return AnalystBranchResult(
        status="completed",
        report=output.fundamentals_report,
        evidence=output.evidence.model_dump(mode="json"),
        tool_call_records=output.tool_call_records,
        report_checks=output.report_checks,
        report_attempts=output.report_attempts,
    )


def _index_input(state: ResearchWorkflowState) -> dict[str, Any]:
    # 大盘研究按日期取数，没有个股代码；State 中的分析日期映射到角色的 requested_date。
    return {"requested_date": state["analysis_date"]}


def _index_branch(
    output: IndexEnvironmentAnalystOutput,
    state: ResearchWorkflowState,
) -> AnalystBranchResult:
    if output.evidence.requested_date.isoformat() != state["analysis_date"]:
        raise ValueError("大盘分析证据日期与本次任务分析日期不一致")
    return AnalystBranchResult(
        status="completed",
        report=output.report,
        evidence=output.evidence.model_dump(mode="json"),
        tool_call_records=output.tool_call_records,
        report_attempts=output.report_attempts,
    )


def _sector_input(state: ResearchWorkflowState) -> dict[str, Any]:
    return {"symbol": state["symbol"], "requested_date": state["analysis_date"]}


def _sector_branch(output: SectorAnalystOutput, state: ResearchWorkflowState) -> AnalystBranchResult:
    if (output.evidence.symbol, output.evidence.requested_date.isoformat()) != (
        state["symbol"], state["analysis_date"],
    ):
        raise ValueError("板块分析证据与本次任务标的或日期不一致")
    return AnalystBranchResult(
        status="completed",
        report=output.report,
        evidence=output.evidence.model_dump(mode="json"),
        tool_call_records=output.tool_call_records,
        report_checks=output.report_checks,
        report_attempts=output.report_attempts,
    )


def _news_input(state: ResearchWorkflowState) -> dict[str, Any]:
    return {"symbol": state["symbol"], "requested_date": state["analysis_date"]}


def _news_branch(output: NewsAnalystOutput, state: ResearchWorkflowState) -> AnalystBranchResult:
    if (output.evidence.symbol, output.evidence.requested_date.isoformat()) != (
        state["symbol"], state["analysis_date"],
    ):
        raise ValueError("新闻分析证据与本次任务标的或日期不一致")
    return AnalystBranchResult(
        status="completed",
        report=output.report,
        evidence=output.evidence.model_dump(mode="json"),
        tool_call_records=output.tool_call_records,
        report_attempts=output.report_attempts,
    )


def _social_input(state: ResearchWorkflowState) -> dict[str, Any]:
    return {"symbol": state["symbol"], "requested_date": state["analysis_date"]}


def _social_branch(output: SocialAnalystOutput, state: ResearchWorkflowState) -> AnalystBranchResult:
    if (output.evidence.symbol, output.evidence.requested_date.isoformat()) != (
        state["symbol"], state["analysis_date"],
    ):
        raise ValueError("社交情绪证据与本次任务标的或日期不一致")
    return AnalystBranchResult(
        status="completed", report=output.report,
        evidence=output.evidence.model_dump(mode="json"),
        tool_call_records=output.tool_call_records,
        report_checks=output.report_checks,
        report_attempts=output.report_attempts,
    )


def _extension_branch(output, state):
    if (output.evidence["symbol"], output.evidence["requested_date"]) != (state["symbol"], state["analysis_date"]):
        raise ValueError("扩展分析师证据与任务不匹配")
    return AnalystBranchResult(status="completed", **output.model_dump())


DEFAULT_NODE_ADAPTERS: dict[str, AgentNodeAdapter] = {
    **{name: AgentNodeAdapter(name, f"research_{name}", FundamentalsRequest, ExtensionOutput,
                              _fundamentals_input, lambda value: value, _extension_branch)
       for name in ("chip_analyst", "valuation_analyst")},
    "market_analyst": AgentNodeAdapter(
        node_id="market_analyst",
        agent_id="research_market_analyst",
        input_schema=MarketAnalystInput,
        output_schema=MarketAnalystOutput,
        build_input=_market_input,
        prepare_agent_input=lambda value: value.model_dump(mode="python"),
        build_branch_result=_market_branch,
    ),
    "fundamentals_analyst": AgentNodeAdapter(
        node_id="fundamentals_analyst",
        agent_id="research_fundamentals_analyst",
        input_schema=FundamentalsRequest,
        output_schema=FundamentalsAnalystOutput,
        build_input=_fundamentals_input,
        prepare_agent_input=lambda value: value,
        build_branch_result=_fundamentals_branch,
    ),
    "index_analyst": AgentNodeAdapter(
        node_id="index_analyst",
        agent_id="research_index_environment_analyst",
        input_schema=IndexEnvironmentRequest,
        output_schema=IndexEnvironmentAnalystOutput,
        build_input=_index_input,
        prepare_agent_input=lambda value: value,
        build_branch_result=_index_branch,
    ),
    "sector_analyst": AgentNodeAdapter(
        node_id="sector_analyst",
        agent_id="research_sector_analyst",
        input_schema=SectorRequest,
        output_schema=SectorAnalystOutput,
        build_input=_sector_input,
        prepare_agent_input=lambda value: value,
        build_branch_result=_sector_branch,
    ),
    "news_analyst": AgentNodeAdapter(
        node_id="news_analyst",
        agent_id="research_news_analyst",
        input_schema=NewsRequest,
        output_schema=NewsAnalystOutput,
        build_input=_news_input,
        prepare_agent_input=lambda value: value,
        build_branch_result=_news_branch,
    ),
    "social_analyst": AgentNodeAdapter(
        node_id="social_analyst",
        agent_id="research_social_analyst",
        input_schema=SocialRequest,
        output_schema=SocialAnalystOutput,
        build_input=_social_input,
        prepare_agent_input=lambda value: value,
        build_branch_result=_social_branch,
    ),
}
