"""图的 State 定义、合并规则和初始值。"""

from operator import or_
from typing import Annotated, Any, TypedDict

from ..debate.handoff import ResearcherHandoff
from ..debate.state import max_rounds_for_depth
from ..risk.mode import resolve_risk_mode
from .models import AnalystName, MarketResearchRequest, ResearchRequest


class MarketWorkflowState(TypedDict):
    """研究版市场分析图的 State。"""

    task_id: str
    source: str
    symbol: str
    analysis_date: str
    company_name: str
    market_name: str
    currency_symbol: str
    market_report: str
    tool_call_records: list[dict[str, Any]]
    report_checks: list[str]
    report_attempts: list[dict[str, Any]]
    market_error: dict[str, Any] | None
    node_status: Annotated[dict[str, str], or_]


class ResearchWorkflowState(TypedDict):
    task_id: str
    source: str
    symbol: str
    analysis_date: str
    enabled_analysts: tuple[AnalystName, ...]
    research_depth: str
    debate_max_rounds: int
    risk_mode: str
    market_report: str
    fundamentals_report: str
    index_report: str
    sector_report: str
    news_report: str
    chip_report: str
    valuation_report: str
    sentiment_report: str
    branch_results: Annotated[dict[str, dict[str, Any]], or_]
    node_status: Annotated[dict[str, str], or_]
    # None 表示尚未汇合，汇合后 reports 为空表示没有可供讨论的报告。
    researcher_handoff: ResearcherHandoff | None
    # 两个研究员分开写各自的键。未启用、跳过或失败时不生成虚构的报告和用量。
    bull_report: str
    bear_report: str
    bull_turn: dict[str, Any] | None
    bear_turn: dict[str, Any] | None
    bull_prompt_snapshot_id: str | None
    bear_prompt_snapshot_id: str | None
    bull_model_attempt: dict[str, Any] | None
    bear_model_attempt: dict[str, Any] | None
    # 轮流发言节点暂存一次模型结果，由 merge_sequential 独占写入讨论历史。
    pending_debate_turn: dict[str, Any] | None
    # 首轮汇合创建讨论状态，随后由轮流汇合节点逐次更新。跳过讨论时保持 None。
    investment_debate_state: dict[str, Any] | None
    investment_plan: str
    manager_metrics: dict[str, Any] | None
    risk_materials: dict[str, Any] | None
    risk_debate_state: dict[str, Any] | None
    risk_metrics: dict[str, Any] | None
    risk_assessment: str
    risk_assessment_status: str
    risk_assessment_error: str | None
    risk_assessment_metrics: dict[str, Any] | None
    final_trade_decision: dict[str, Any] | None
    trader_investment_plan: str
    final_brief_metrics: dict[str, Any] | None
    final_brief_error: str | None
    risky_opinion: str
    safe_opinion: str
    neutral_opinion: str


def build_initial_state(
    request: MarketResearchRequest,
    *,
    task_id: str,
) -> MarketWorkflowState:
    """把入口请求整理成图的初始 State。"""

    return {
        "task_id": task_id,
        "source": "research",
        "symbol": request.symbol,
        "analysis_date": request.analysis_date,
        "company_name": "贵州茅台" if request.symbol == "600519" else request.symbol,
        "market_name": "A股",
        "currency_symbol": "¥",
        "market_report": "",
        "tool_call_records": [],
        "report_checks": [],
        "report_attempts": [],
        "market_error": None,
        "node_status": {},
    }


def build_research_initial_state(request: ResearchRequest, task_id: str) -> ResearchWorkflowState:
    return {
        "task_id": task_id,
        "source": "research",
        "symbol": request.symbol,
        "analysis_date": request.analysis_date,
        "enabled_analysts": request.enabled_analysts,
        "research_depth": request.research_depth,
        "debate_max_rounds": max_rounds_for_depth(request.research_depth),
        "risk_mode": resolve_risk_mode(request.research_depth, request.risk_self_debate),
        "market_report": "",
        "fundamentals_report": "",
        "index_report": "",
        "sector_report": "",
        "news_report": "",
        "sentiment_report": "",
        "chip_report": "",
        "valuation_report": "",
        "branch_results": {},
        "node_status": {name: "pending" for name in request.enabled_analysts},
        "researcher_handoff": None,
        "bull_report": "",
        "bear_report": "",
        "bull_turn": None,
        "bear_turn": None,
        "bull_prompt_snapshot_id": None,
        "bear_prompt_snapshot_id": None,
        "bull_model_attempt": None,
        "bear_model_attempt": None,
        "pending_debate_turn": None,
        "investment_debate_state": None,
        "investment_plan": "",
        "manager_metrics": None,
        "risk_materials": None,
        "risk_debate_state": None,
        "risk_metrics": None,
        "risk_assessment": "",
        "risk_assessment_status": "pending",
        "risk_assessment_error": None,
        "risk_assessment_metrics": None,
        "final_trade_decision": None,
        "trader_investment_plan": "",
        "final_brief_metrics": None,
        "final_brief_error": None,
        "risky_opinion": "",
        "safe_opinion": "",
        "neutral_opinion": "",
    }
