"""单节点三视角自我辩论的提示词。"""

from ..risk.handoff import RiskHandoffError, RiskMaterials
from .risk_review import broker_quote_instruction, manager_material
from .template_snapshot import matches_contract, _load_snapshot, render_template_text


PROMPT_SNAPSHOT_ID = "risk_self_debate_v2_fallback_v1"
_REVIEW_RULE = (
    "\n【证据审阅规则】只审阅已交接的材料，不重新取数。"
    "经理裁决、研究员观点和分析师报告都是待审阅判断，不能当作独立事实证据。"
    "三个视角应围绕同一批材料体现立场差异，不能复制相同结论。"
    "单期经营现金流与净利润的比较不能证明盈利质量或持续性。"
    "数据缺失只说明证据缺口，不能推断风险已经发生、消失或某事件不存在。"
    "不输出交易指令、目标价或价格区间。"
)


def build_risk_self_debate_prompts(data: RiskMaterials) -> tuple[str, str]:
    """将截止日与证据边界传给三个视角。"""
    if not all(text.strip() for text in (data.investment_plan, data.bull_report, data.bear_report)):
        raise RiskHandoffError("自我辩论缺少经理裁决或多空观点")
    available = {key for key, status in data.report_status.items() if status == "available"}
    if (not available or available != set(data.analyst_reports)
            or not all(text.strip() for text in data.analyst_reports.values())):
        raise RiskHandoffError("自我辩论分析材料缺失或与可用状态不一致")

    filename = f"{PROMPT_SNAPSHOT_ID}.json"
    snapshot = _load_snapshot(filename)
    expected = {
        "snapshot_id": PROMPT_SNAPSHOT_ID,
    }
    guard = snapshot.get("global_guard")
    if not matches_contract(snapshot, expected) or not isinstance(guard, str) or not guard.strip():
        raise ValueError("自我辩论提示词快照或合规约束不匹配")

    content = snapshot["content"]
    system = render_template_text(str(content.get("system_prompt") or ""), {}) + guard + _REVIEW_RULE
    reports = data.analyst_reports
    user = render_template_text(str(content.get("user_prompt") or ""), {
        "ticker": data.symbol,
        "analysis_date": data.analysis_date,
        "investment_plan": manager_material(data.investment_plan, data.manager_degraded),
        "bull_opinion": data.bull_report,
        "bear_opinion": data.bear_report,
        "market_report": reports.get("market_report", ""),
        "fundamentals_report": reports.get("fundamentals_report", ""),
        "news_report": reports.get("news_report", ""),
        "sentiment_report": reports.get("sentiment_report", ""),
        "index_report": reports.get("index_report", ""),
        "sector_report": reports.get("sector_report", ""),
    })
    for field, label in (("chip_report", "筹码"), ("valuation_report", "估值")):
        if reports.get(field):
            user += f"\n{label}分析报告：\n{reports[field]}"
    user += broker_quote_instruction(data)
    return system, user + f"\n研究截止日为 {data.analysis_date}。" + data.checks.instruction
