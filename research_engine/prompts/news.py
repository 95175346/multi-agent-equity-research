"""新闻分析师提示词：加载 MongoDB 命中模板的本地只读快照。"""

from dataclasses import dataclass

from ..schemas.news import NewsRequest
from ..data.company import company_name as lookup_company_name
from .template_snapshot import build_snapshot_prompts


@dataclass(frozen=True)
class NewsPrompts:
    system: str
    user: str
    analysis: str


def build_news_prompts(request: NewsRequest, *, database=None) -> NewsPrompts:
    date_text = request.requested_date.isoformat()
    company_name = lookup_company_name(database, request.symbol)
    variables = {
        "ticker": request.symbol,
        "company_name": company_name,
        "market_name": "中国A股",
        "market_type": "A股",
        "current_date": date_text,
        "analysis_date": date_text,
        "tool_names": ", ".join(("get_stock_news_headlines_unified", "get_stock_news_details_unified")),
    }
    system, user = build_snapshot_prompts(
        "news_analyst_v2_neutral_v7.json", variables,
    )
    analysis = (
        f"核对 {request.symbol} 的事件清单。区分首次披露、二次转述与后续进展。"
        "每条列出消息日期、可核实的来源、事实和可能的经营影响。缺少正文时标明仅有标题。"
        "最后列出未解决的分歧及可以验证判断的后续材料。"
    )
    return NewsPrompts(system=system, user=user, analysis=analysis)
