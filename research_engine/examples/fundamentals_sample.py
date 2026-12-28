"""Synthetic financial inputs for the offline demo."""

from datetime import date

from ..schemas.fundamentals import FundamentalsEvidence, FundamentalsRequest


DEMO_REQUEST = FundamentalsRequest(symbol="600519", requested_date=date(2026, 11, 29))


def load_demo_fundamentals_evidence() -> FundamentalsEvidence:
    source = "synthetic_demo"
    return FundamentalsEvidence.model_validate({
        "symbol": "600519",
        "requested_date": "2026-11-29",
        "valuation_cutoff_date": "2026-11-28",
        "company": {
            "status": "available",
            "source": source,
            "data": {"name": "示例企业（虚构）", "industry": "示例行业", "board": "主板"},
        },
        "financial_snapshot": {
            "status": "available",
            "source": source,
            "data": {
                "roe": {"value": 14.2, "unit": "percent", "basis": "report_snapshot"},
                "debt_to_assets": {"value": 18.3, "unit": "percent", "basis": "report_snapshot"},
            },
        },
        "quarterly_statement": {
            "status": "missing", "source": source,
            "reason": "演示数据不含季度财报",
        },
        "cash_flow": {"status": "missing", "source": source, "reason": "未获取到最近季度现金流量表"},
        "valuation_snapshot": {"status": "missing", "source": source, "reason": "未返回估值快照及实际数据日"},
        "historical_valuation": {"status": "missing", "source": source, "reason": "未返回历史估值分位"},
        "peer_comparison": {"status": "missing", "source": source, "reason": "同行工具未取得行业信息"},
    })
