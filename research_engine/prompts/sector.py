"""板块分析师提示词：基于节点返回的证据成稿。"""

from dataclasses import dataclass

from ..schemas.sector import SectorRequest
from .template_snapshot import build_snapshot_prompts


@dataclass(frozen=True)
class SectorPrompts:
    system: str
    user: str
    analysis: str


def build_sector_prompts(request: SectorRequest) -> SectorPrompts:
    symbol = request.symbol
    analysis_date = request.requested_date.isoformat()
    system, user = build_snapshot_prompts(
        "sector_analyst_v2_neutral_v9.json",
        {
            "ticker": symbol,
            "company_name": symbol,
            "market_name": "中国A股",
            "market_type": "A股",
            "analysis_date": analysis_date,
            "current_date": analysis_date,
            "start_date": "",
            "currency_name": "人民币",
            "currency_symbol": "¥",
            "tool_names": "",
        },
        tool_guidance_override=(
            "板块数据已由节点收集。仅分析本次提供的行业及概念数据。"
            "请基于消息中已经提供的综合取数原文进行解读，不要发起或输出工具调用。"
        ),
    )
    system = system.replace(
        "1. 在分析之前，必须先调用相关工具获取真实数据。",
        "1. 数据已预先获取：板块分析师节点已调用综合取数函数；成稿阶段只分析已提供的数据。",
    )
    system = system.replace(
        "2. 调用工具时，优先使用 user_prompt 中给出的股票代码和日期参数，不要擅自改成其他值。",
        "2. 本次请求的股票代码和日期已写入成稿要求；实际数据日期只能依据综合取数原文。",
    )
    analysis = f"""请基于 Agent 节点已获取的板块综合数据，为 {symbol} 撰写行业研究报告。
请求分析日期：{analysis_date}

请按以下结构组织报告：
一、数据获取结果与主行业归属说明
二、行业发展阶段与周期位置
三、竞争格局与市场结构
四、资金流向与市场热度
五、同业对比
六、风险线索与后续观察事项
七、综合评估

第一节说明三个证据维度的返回状态。只有工具明确返回股票基础行业字段时才确定主行业；缺少时不得按模型记忆、公司名称或常见分类推定行业。
分别解释综合取数原文中的板块表现、板块资金流向与轮动、同行比较内容。只对原文明确返回的维度作判断；原文缺少某维度时说明该维度未提供，不得补查或用其他维度补写。
资金排名样本缺失时，不得声称目标行业或股票“未进入前列”；没有返回同行或估值时，不得列举同行、估值和经营指标。不得补充工具未返回的北向资金、市场份额、集中度或产业数据。行业与个股资金流口径必须区分。
结论须能回溯到综合取数原文，保持研究观察口径，不输出投资建议、目标价、仓位或执行计划。不要请求、生成或复述工具调用。"""
    return SectorPrompts(system=system, user=user, analysis=analysis)
