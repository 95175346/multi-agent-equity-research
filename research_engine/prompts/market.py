"""第一阶段市场分析师的研究版提示词。"""

from dataclasses import dataclass
from typing import Mapping

from .template_snapshot import build_snapshot_prompts


MARKET_REPORT_HEADINGS = (
    "股票基本信息",
    "技术指标分析",
    "价格趋势分析",
    "综合评估",
    "对整体研究结论的影响",
    "后续观察点",
)
MARKET_REPORT_INDICATOR_HEADINGS = (
    "1. 移动平均线（MA）分析",
    "2. MACD 指标分析",
    "3. RSI 相对强弱指标",
    "4. 布林带（BOLL）分析",
)
MARKET_REPORT_TREND_HEADINGS = (
    "1. 短期趋势（5-10 个交易日）",
    "2. 中期趋势（20-60 个交易日）",
    "3. 成交量分析",
)
MARKET_REPORT_SUMMARY_LABELS = ("偏强的证据", "偏弱或边际转弱的证据", "主要冲突点")
MARKET_REPORT_CLOSING = "本报告仅供研究参考。"


@dataclass(frozen=True)
class MarketAnalystPrompts:
    system: str
    user: str
    analysis: str


def build_market_analyst_prompts(state: Mapping[str, object]) -> MarketAnalystPrompts:
    symbol = str(state["symbol"])
    ticker = symbol
    company_name = str(state.get("company_name") or symbol)
    market_name = str(state.get("market_name") or "未知市场")
    currency_name = str(state.get("currency_name") or "人民币")
    currency_symbol = str(state.get("currency_symbol") or "¥")
    analysis_date = str(state["analysis_date"])

    system, user = build_snapshot_prompts(
        "market_analyst_v2_neutral_v14.json",
        {
            "ticker": symbol,
            "company_name": company_name,
            "market_type": str(state.get("market_type") or "A股"),
            "market_name": market_name,
            "analysis_date": analysis_date,
            "current_date": analysis_date,
            "currency_name": currency_name,
            "currency_symbol": currency_symbol,
            "tool_names": "get_stock_market_data_unified",
        },
    )

    user += f"\n行情工具的 start_date 和 end_date 均传 {analysis_date}，回看窗口由工具自动计算。"
    outline = [f"## {heading}" for heading in MARKET_REPORT_HEADINGS]
    outline[1] += "\n" + "\n".join(f"### {heading}" for heading in MARKET_REPORT_INDICATOR_HEADINGS)
    outline[2] += "\n" + "\n".join(f"### {heading}" for heading in MARKET_REPORT_TREND_HEADINGS)
    headings = "\n".join(outline)
    summary_labels = "、".join(f"「{label}」" for label in MARKET_REPORT_SUMMARY_LABELS)
    analysis = (
        f"以 {analysis_date} 为截止点分析 {ticker}。写明实际行情日期、收盘价、成交量及其单位。"
        "以收盘价减均线的差值核实上下关系，均线斜率另行描述。区分不同周期指标的横向排序与时间变化。"
        "用以下 Markdown 标题，分别回答每节的核心问题。\n"
        f"{headings}\n归纳时分列{summary_labels}。末行写 {MARKET_REPORT_CLOSING}"
    )
    return MarketAnalystPrompts(system=system, user=user, analysis=analysis)
