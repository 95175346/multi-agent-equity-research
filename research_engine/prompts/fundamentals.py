"""基本面分析师的角色、证据约束和报告提示词。"""


from ..schemas.fundamentals import FundamentalsRequest
from .template_snapshot import build_snapshot_prompts


FUNDAMENTALS_HEADINGS = (
    "核心观察",
    "公司概况",
    "财务与经营信号",
    "估值背景",
    "机会与风险平衡",
    "对整体研究结论的影响",
    "总结",
)
FINANCIAL_HEADINGS = (
    "财务健康度与资本结构",
    "盈利能力",
    "经营质量与现金流匹配",
    "成长性与稳定性",
)
VALUATION_HEADINGS = ("绝对估值", "相对估值", "历史分位", "市场已计入的预期")
OPPORTUNITY_HEADINGS = ("可验证的积极因素", "主要不确定性", "平衡判断")

def build_fundamentals_analyst_prompts(
    request: FundamentalsRequest,
    *,
    company_name: str | None = None,
) -> tuple[str, str, str]:
    system, user = build_snapshot_prompts(
        "fundamentals_analyst_v2_neutral_v21.json",
        {
            "ticker": request.symbol,
            "company_name": company_name or request.symbol,
            "market_name": "中国A股",
            "market_type": "A股",
            "analysis_date": request.requested_date.isoformat(),
            "current_date": request.requested_date.isoformat(),
            "currency_name": "人民币",
            "currency_symbol": "¥",
            "tool_names": "get_fundamentals_evidence",
        },
    )
    return system, user, build_fundamentals_report_prompt(request)


def build_fundamentals_report_prompt(request: FundamentalsRequest) -> str:
    layout = "\n".join(
        "\n".join(["## " + name] + ["### " + child for child in children])
        for name, children in report_sections()
    )
    return (
        f"整理 {request.symbol} 在 {request.requested_date} 可验证的财务证据。按下列标题分节，"
        "保留数据不完整的章节并解释影响。区分报告期、披露日和行情日。"
        "绝对金额请按币种统一，历史分位注明覆盖日期与样本数量。同行静态估值仅和同口径指标比较。\n" + layout
    )


def report_sections() -> tuple[tuple[str, tuple[str, ...]], ...]:
    return tuple(zip(FUNDAMENTALS_HEADINGS, (
        (), (), FINANCIAL_HEADINGS, VALUATION_HEADINGS, OPPORTUNITY_HEADINGS, (), (),
    )))
