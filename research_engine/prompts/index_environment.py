"""大盘环境研究研究提示词。"""

from dataclasses import dataclass

from ..schemas.index_environment import IndexEnvironmentRequest
from .template_snapshot import build_snapshot_prompts


@dataclass(frozen=True)
class IndexEnvironmentPrompts:
    system: str
    user: str
    analysis: str


def build_index_environment_prompts(
    request: IndexEnvironmentRequest,
) -> IndexEnvironmentPrompts:
    analysis_date = request.requested_date.isoformat()
    system, user = build_snapshot_prompts(
        "index_analyst_v2_neutral_v19.json",
        {
            "ticker": "",
            "company_name": "",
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
            "大盘数据由节点预先收集。请直接分析给定的证据。"
            "请基于消息中已经提供的综合取数原文进行解读，不要发起或输出工具调用。"
            "若原文返回最近可用交易日数据，报告必须引用原文明确提供的实际数据日期。"
        ),
    )
    system = system.replace(
        "1. **必须先调用工具**：在分析之前，必须先调用相关工具获取真实数据。",
        "1. **数据已预先获取**：大盘分析师节点已调用综合取数函数；成稿阶段只分析已提供的数据。",
    )
    system = system.replace(
        "2. **必须使用指定参数**：调用工具时，优先使用 user_prompt 中给出的日期参数，不要擅自改成其他日期。",
        "2. **请求日期必须保持一致**：本次请求日期已写入成稿要求；实际数据日期只能依据综合取数原文。",
    )
    analysis = f"""基于 Agent 节点已获取的综合数据，生成大盘环境研究报告。

按以下章节组织：
一、数据可用性说明
二、大盘趋势与技术形态
三、资金流向
四、市场情绪与市场宽度
五、市场周期与系统性风险
六、正反证据的事实型平衡评估
七、综合评估（研究口径）

逐个说明综合取数原文中可识别维度的数据状态、来源、实际数据日期和缺失原因。综合入口没有单独返回的维度应说明“未单独提供”，不得补查或推断。只要证据不支持方向判断，就明确写无法判断或结论倾向中性，并说明限制来自数据缺失还是数据源错误。不得把“暂无数据”解释成市场平静，也不得把接口错误解释成资金流入或流出。请求日期为 {request.requested_date.isoformat()}；不得将其冒充实际数据日期。不要请求、生成或复述工具调用。"""
    return IndexEnvironmentPrompts(system=system, user=user, analysis=analysis)
