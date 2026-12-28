"""第一阶段固定演示样例。此模块不查询行情服务或数据库。"""

from ..schemas.market import MarketEvidence


_DEMO_EVIDENCE = MarketEvidence(
    symbol="600519",
    requested_date="2026-11-29",
    actual_data_date="2026-11-27",
    close=102.50,
    change_percent=0.49,
    volume_shares=120000,
    indicators={"ma5": 101.50},
    source="synthetic_demo",
)


def load_demo_evidence(symbol: str, analysis_date: str) -> MarketEvidence:
    """返回报告样例中的固定证据，并拒绝把它套用于其他请求。"""

    if symbol != _DEMO_EVIDENCE.symbol or analysis_date != _DEMO_EVIDENCE.requested_date:
        raise ValueError(
            "第一阶段固定样例仅支持 600519 在 2026-11-29 的请求，"
            "其他标的将在行情数据接入阶段支持"
        )

    return _DEMO_EVIDENCE.model_copy(deep=True)


def format_demo_market_evidence(evidence: MarketEvidence) -> str:
    """把固定样例序列化成 Agent 工具消息中的文本。"""

    return "\n".join(
        [
            f"股票代码：{evidence.symbol}",
            f"请求分析日期：{evidence.requested_date}",
            f"实际数据日期：{evidence.actual_data_date}",
            f"收盘价：{evidence.close:.2f}",
            f"涨跌幅：{evidence.change_percent:+.2f}%",
            f"成交量：{evidence.volume_shares:,} 股",
            f"MA5：{evidence.indicators['ma5']:.2f}",
            f"数据来源：{evidence.source}",
        ]
    )
