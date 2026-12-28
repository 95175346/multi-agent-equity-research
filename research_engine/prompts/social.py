"""社交媒体分析师当前版本与运行时变量渲染。"""

from dataclasses import dataclass
from .template_snapshot import _load_snapshot

from ..schemas.social import SocialRequest
from ..data.company import company_name as lookup_company_name
from .template_snapshot import build_snapshot_prompts


@dataclass(frozen=True)
class SocialPrompts:
    system: str
    user: str
    analysis: str


def build_social_prompts(request: SocialRequest, *, database=None) -> SocialPrompts:
    current_date = request.requested_date.isoformat()
    company_name = lookup_company_name(database, request.symbol)
    variables = {
        "ticker": request.symbol,
        "company_name": company_name,
        "market_name": "中国A股",
        "market_type": "A股",
        "current_date": current_date,
        "analysis_date": current_date,
        "start_date": "",
        "currency_name": "人民币",
        "currency_symbol": "¥",
        "tool_names": "get_stock_sentiment_unified",
    }
    system, user = build_snapshot_prompts(
        "social_analyst_v2_neutral_v9.json", variables,
    )
    snapshot = _load_snapshot("social_analyst_v2_neutral_v9.json")
    content = snapshot["content"]
    analysis = "\n\n".join(
        str(content.get(key, "")) for key in ("analysis_requirements", "output_format", "constraints")
        if content.get(key)
    )
    return SocialPrompts(system=system, user=user, analysis=analysis)
