"""风险情景角色共用的材料检查与模板渲染。"""

import re

from ..risk.handoff import RiskMaterials, RiskDebateState, RiskHandoffError
from ..schemas.research_manager import ResearchManagerOutput
from .stage_reports import ANALYST_LABELS, BROKER_REPORT_RULE, RESEARCH_LABELS, aggregate_stage_reports
from .template_snapshot import matches_contract, _load_snapshot, build_snapshot_prompts


def manager_material(plan: str, degraded: bool) -> str:
    if not degraded:
        return plan
    return ("【待核实的经理原文】结构校验失败，内容可能截断。请以本期材料为准，"
            "逐项复核，禁止推测缺失的倾向、评分或结论。\n" + plan)


def broker_quote_instruction(data: RiskMaterials) -> str:
    reports = (data.bull_report, data.bear_report, *data.analyst_reports.values())
    return "\n" + BROKER_REPORT_RULE if any("目标价" in text for text in reports) else ""


def quote_options(role: str, source: str) -> str:
    """从本轮发言摘取连续短句，排除标题和对其他角色的转引。"""
    excerpts = []
    for part in re.split(r"[。！？；\n]", source.replace("**", "")):
        text = part.strip()
        if not 10 <= len(text) <= 100 or text.startswith("#") or "「" in text or "」" in text:
            continue
        excerpts.append(f"{role}原文：「{text}」")
        if len(excerpts) == 3:
            break
    if not excerpts:
        return ""
    return f"\n以下是本轮{role}方的可选摘录。选一条连同标签、冒号和引号整行复制。\n" + "\n".join(excerpts)


def render_risk_prompts(
    data: RiskMaterials, debate: RiskDebateState, *, snapshot_id: str,
) -> tuple[str, str]:
    """复用已验收材料，沿用当前模板的直接字段与阶段聚合字段。"""
    if not all(text.strip() for text in (data.investment_plan, data.bull_report, data.bear_report)):
        raise RiskHandoffError("风险审阅缺少经理裁决或多空观点")
    if not data.manager_degraded:
        ResearchManagerOutput.model_validate_json(data.investment_plan)
    available = {key for key, status in data.report_status.items() if status == "available"}
    if (not available or available != set(data.analyst_reports)
            or not all(text.strip() for text in data.analyst_reports.values())):
        raise RiskHandoffError("风险审阅分析材料缺失或与可用状态不一致")

    filename = f"{snapshot_id}.json"
    snapshot = _load_snapshot(filename)
    expected = {
        "snapshot_id": snapshot_id,
    }
    guard = snapshot.get("global_guard")
    if (not matches_contract(snapshot, expected)
            or not isinstance(guard, str) or not guard.strip()):
        raise ValueError("风险提示词快照或合规约束不匹配")

    # 同一份正文填入直接字段和当前模板的阶段聚合区，避免旧字段名造成观点丢失。
    opinions = {"bull_report": data.bull_report, "bear_report": data.bear_report}
    system, user = build_snapshot_prompts(filename, {
        "ticker": data.symbol,
        "investment_plan": manager_material(data.investment_plan, data.manager_degraded),
        "bull_opinion": data.bull_report,
        "bear_opinion": data.bear_report,
        "risky_opinion": debate.current_risky_response.removeprefix("Risky Analyst: "),
        "safe_opinion": debate.current_safe_response.removeprefix("Safe Analyst: "),
        **data.analyst_reports,
        "analyst_reports": aggregate_stage_reports(data.analyst_reports, ANALYST_LABELS),
        "research_reports": aggregate_stage_reports(opinions, RESEARCH_LABELS),
        "history": debate.history,
        "current_risky_response": debate.current_risky_response,
        "current_safe_response": debate.current_safe_response,
        "current_neutral_response": debate.current_neutral_response,
    })
    return system + guard, user + broker_quote_instruction(data)
