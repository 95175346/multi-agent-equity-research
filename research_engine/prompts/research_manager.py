"""从经理输入构造本轮所需的两条消息，不访问数据库或调用模型。"""

from langchain_core.messages import HumanMessage, SystemMessage

from ..debate.manager_handoff import ResearchManagerInput
from .stage_reports import ANALYST_LABELS, RESEARCH_LABELS, aggregate_stage_reports
from .template_snapshot import matches_contract, _load_snapshot, build_snapshot_prompts


PROMPT_SNAPSHOT_ID = "research_manager_v2_neutral_v12"
SNAPSHOT_FILE = f"{PROMPT_SNAPSHOT_ID}.json"


def build_research_manager_messages(
    request: ResearchManagerInput,
    *,
    company_name: str = "",
    market_name: str = "",
    currency_name: str = "",
    currency_symbol: str = "",
    current_price: str = "",
    memory_context: str = "",
) -> list[SystemMessage | HumanMessage]:
    """用最新双方观点渲染快照。完整轮次仍保留给审计和后续辩论反思。"""
    snapshot = _load_snapshot(SNAPSHOT_FILE)
    expected = {
        "snapshot_id": PROMPT_SNAPSHOT_ID,
    }
    if not matches_contract(snapshot, expected):
        raise ValueError("角色模板标识或输出契约不匹配")
    prefix, guard = snapshot.get("schema_prefix"), snapshot.get("global_guard")
    if not isinstance(prefix, str) or not prefix.strip() or not isinstance(guard, str) or not guard.strip():
        raise ValueError("研究经理缺少输出契约或合规约束")

    opinions = {"bull_report": request.bull_report, "bear_report": request.bear_report}
    summary = "辩论总结：\n"
    for field, text in opinions.items():
        summary += f"\n{field}: {text[:200]}...\n"
    if memory_context:
        summary += "\n\n" + memory_context

    # v12 同时引用单独观点和全部研究员观点，保留两处原文。模板没有完整历史占位符。
    analyst_material = aggregate_stage_reports(request.analyst_reports, ANALYST_LABELS)
    if request.metric_scope.strip():
        analyst_material = (
            analyst_material + "\n\n" if analyst_material else ""
        ) + request.metric_scope.strip()
    variables = {
        "ticker": request.symbol,
        "analysis_date": request.analysis_date,
        "company_name": company_name or request.symbol,
        "market_name": market_name,
        "currency_name": currency_name,
        "currency_symbol": currency_symbol,
        "current_price": current_price or "未知",
        **opinions,
        "debate_summary": summary,
        "analyst_reports": analyst_material,
        "research_reports": aggregate_stage_reports(opinions, RESEARCH_LABELS),
    }
    system, user = build_snapshot_prompts(SNAPSHOT_FILE, variables)
    if request.metric_scope.strip():
        user += (
            "\n指标口径要求：历史分位按 0–100 解释，越接近 100 表示当前指标在样本窗口中越高，"
            "越接近 0 表示越低；不得把高百分位写成低位或极低。中位数与算术平均数不得混称。"
            "上游报告正文与确定性指标口径冲突时，以确定性指标口径为准。"
        )
    return [SystemMessage(content=prefix + system + guard), HumanMessage(content=user)]
