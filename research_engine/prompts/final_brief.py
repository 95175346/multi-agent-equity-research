"""研究整合员的本地提示词快照与渲染。"""

from __future__ import annotations

from dataclasses import dataclass

from langchain_core.messages import HumanMessage, SystemMessage

from ..schemas.final_brief import FinalBriefInput
from .template_snapshot import matches_contract, _load_snapshot, build_snapshot_prompts


PROMPT_SNAPSHOT_ID = "trader_neutral_v15"


@dataclass(frozen=True)
class FinalBriefPrompts:
    system: str
    user: str


def _status_text(request: FinalBriefInput) -> str:
    if not request.report_status:
        return "未提供逐报告状态。"
    lines = []
    for name, status in request.report_status.items():
        lines.append(f"- {name}: {status}")
    return "\n".join(lines)


def _reports_text(title: str, reports: dict[str, str]) -> str:
    if not reports:
        return f"### {title}\n无可用报告。"
    sections = [f"### {title}"]
    for name, report in reports.items():
        sections.append(f"#### {name}\n{report or '正文为空。'}")
    return "\n\n".join(sections)


def build_final_brief_messages(request: FinalBriefInput) -> list[SystemMessage | HumanMessage]:
    """把固定契约渲染成整合员的两条模型消息。"""

    snapshot = _load_snapshot("trader_neutral_v15.json")
    expected = {
        "snapshot_id": PROMPT_SNAPSHOT_ID,
    }
    if not matches_contract(snapshot, expected):
        raise ValueError("角色模板标识或输出契约不匹配")

    risk_text = request.risk_assessment or "无风险评估正文。"
    if request.risk_assessment_error:
        risk_text += f"\n风险交接或评估说明：{request.risk_assessment_error}"
    decision_text = "无结构化最终判断。"
    if request.final_trade_decision:
        decision_text = str(request.final_trade_decision)

    materials_parts = [
        f"本次任务：{request.task_id}",
        f"股票代码：{request.symbol}",
        f"分析日期：{request.analysis_date}",
        "【研究经理结论】\n" + request.investment_plan,
        f"【风险评估状态】{request.risk_assessment_status}\n{risk_text}",
        "【结构化最终判断】\n" + decision_text,
        "【报告可用性】\n" + _status_text(request),
        _reports_text("分析师报告", request.analyst_reports),
        _reports_text("研究员报告", request.research_reports),
        _reports_text("风险报告", request.risk_reports),
    ]
    if request.metric_scope.strip():
        materials_parts.append(request.metric_scope.strip())
    materials_parts.extend([
        "请只依据上述材料输出四个章节的用户版研究简报。对缺失材料在“当前判断的限制”或“后续关注”中说明。",
        "指标口径要求：每个历史估值分位必须与它所在的上游报告给出的样本窗口和样本范围绑定。不同报告使用不同窗口时，分别列出窗口与对应数值，或在“当前判断的限制”中明确说明窗口差异。"
        "禁止省略窗口，禁止把一个报告的窗口套给另一个报告的数值，禁止把不同窗口的分位合并成单一数值。历史分位按 0–100 百分位解释，越接近 100 表示当前指标在历史窗口中越高，越接近 0 表示越低；高百分位不得写成低位或极低。"
        "同业对比只有部分行业基准时，写明覆盖范围与缺口，不要概括成完全缺失。确定性指标口径中的中位数与算术平均数必须保持原名和原数值，禁止把中位数称为均值或反之。窗口起止与有效交易日样本数必须成对引用，禁止把一份报告的窗口与另一份报告的样本数拼接。PE(TTM) 不得直接与行业静态 PE 中位数比较；若只能提供不同口径，必须明确说明口径差异。若上游报告正文与确定性指标口径冲突，以确定性指标口径为准。",
    ])
    materials = "\n\n".join(materials_parts)
    system, user_prompt = build_snapshot_prompts(
        "trader_neutral_v15.json",
        {"ticker": request.symbol, "analysis_date": request.analysis_date},
    )
    return [SystemMessage(content=system), HumanMessage(content=user_prompt + "\n\n" + materials)]
