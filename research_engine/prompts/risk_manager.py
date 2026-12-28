"""从已核对的本地提示词快照构造风险评估师请求。"""

from langchain_core.messages import HumanMessage, SystemMessage

from ..risk.assessment_handoff import RiskAssessmentInput
from .risk_review import manager_material
from .template_snapshot import matches_contract, COMPLIANCE_GUARD, _load_snapshot, build_snapshot_prompts

PROMPT_SNAPSHOT_ID = "risk_manager_v2_neutral_v13"
SNAPSHOT_FILE = f"{PROMPT_SNAPSHOT_ID}.json"


def build_risk_manager_messages(request: RiskAssessmentInput) -> list:
    snapshot = _load_snapshot(SNAPSHOT_FILE)
    expected = {
        "snapshot_id": PROMPT_SNAPSHOT_ID,
    }
    if not matches_contract(snapshot, expected):
        raise ValueError("角色模板标识或输出契约不匹配")
    research_material = "\n\n".join(
        f"【{name}】\n{text}" for name, text in request.analyst_reports.items() if text.strip()
    )
    if request.metric_scope.strip():
        research_material = (research_material + "\n\n" if research_material else "") + request.metric_scope.strip()
    variables = {
        "ticker": request.symbol,
        "company_name": request.symbol,
        "market_name": "A股",
        "analysis_date": request.analysis_date,
        "currency_name": "人民币",
        "currency_symbol": "¥",
        "current_price": "未知",
        "investment_plan": manager_material(request.investment_plan, request.manager_degraded),
        "risky_opinion": request.risky_opinion,
        "safe_opinion": request.safe_opinion,
        "neutral_opinion": request.neutral_opinion,
        "debate_summary": "",
        "research_reports": research_material,
        "risk_reports": "\n\n".join(
            f"【{label}】\n{text}" for label, text in (
                ("激进风险观点", request.risky_opinion),
                ("保守风险观点", request.safe_opinion),
                ("中性风险观点", request.neutral_opinion),
            ) if text.strip()
        ),
    }
    system, user = build_snapshot_prompts(SNAPSHOT_FILE, variables)
    missing = [
        label for label, opinion in (
            ("高弹性（激进）", request.risky_opinion),
            ("防御（保守）", request.safe_opinion),
            ("基准（中性）", request.neutral_opinion),
        ) if not opinion.strip()
    ]
    if missing:
        received = [
            label for label, opinion in (
                ("高弹性（激进）", request.risky_opinion),
                ("防御（保守）", request.safe_opinion),
                ("基准（中性）", request.neutral_opinion),
            ) if opinion.strip()
        ]
        received_text = "、".join(received) or "无"
        user += (
            f"\n本次风险讨论缺席角色为{'、'.join(missing)}。请在 reasoning 开头说明缺席情况。"
            "仅依据实际收到的观点和研究材料评估，禁止代拟缺席方意见或声称三方达成共识。"
            "少于两份观点时，直接说明证据限制，跳过共识与分歧比较。"
        )
    runtime_prefix = snapshot.get("runtime_schema_prefix", "")
    if not isinstance(runtime_prefix, str) or not runtime_prefix.strip():
        raise ValueError("角色模板标识或输出契约不匹配")
    user += (
        "\n请按系统开头的 JSON 契约输出。顶层 investment_adjustment 和 final_trade_decision 内的 action 均为必填，"
        "各填一个枚举值（乐观、审慎、中性）。调整理由只写在 reasoning 中。"
        "以下为输出结构，尖括号内为类型说明，按证据填写实际值。\n"
        '{"risk_level":"<低/中/高>","risk_score":<0到1的数字>,"reasoning":"<评估结论>",'
        '"key_risks":["<风险>"],"risk_control":"<验证要求>","investment_adjustment":"<乐观/审慎/中性>",'
        '"final_trade_decision":{"action":"<乐观/审慎/中性>","confidence":<0到1的数字>,'
        '"reasoning":"<依据>","summary":"<摘要>","risk_warning":"<风险提示>"}}'
        "\n指标口径要求：每个历史估值分位必须与其所在上游报告声明的样本窗口和样本范围绑定；不同报告使用不同窗口时，分别列出或说明差异，不得省略窗口，也不得把一个报告的窗口配给另一个报告的数值。"
        "同业对比只有部分行业基准时，写明覆盖范围和缺口，不得概括成完全缺失。"
        "历史分位按 0–100 解释，越接近 100 表示当前指标在历史窗口中越高，越接近 0 表示越低；高百分位不得写成低位或极低。"
        "确定性指标口径中的中位数与算术平均数必须保持原名和原数值，不得混称；上游报告与确定性指标口径冲突时，以后者为准。"
    )
    return [
        SystemMessage(content=runtime_prefix + "\n\n" + system + COMPLIANCE_GUARD),
        HumanMessage(content=user),
    ]
