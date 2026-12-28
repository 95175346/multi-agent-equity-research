from datetime import date
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from research_engine.tools import extension_analysts as tools


@pytest.mark.parametrize("symbol,scale", [("000001", 1000), ("600519", 1000000)])
def test_company_cash_flow_cannot_be_replaced_by_model_per_share(monkeypatch, symbol, scale):
    request = SimpleNamespace(symbol=symbol, requested_date=date(2026, 12, 27))
    records = {"2024-12-31": {}, "2025-12-31": {
        "operating_cash_flow": 120 * scale, "capital_expenditure": 20 * scale,
        "total_liabilities": 40 * scale, "total_assets": 300 * scale}}
    monkeypatch.setattr(tools, "annual_accounts", lambda *args: records)
    monkeypatch.setattr(tools, "valuation_series", lambda *args: [])
    monkeypatch.setattr(tools, "valuation_snapshot", lambda series: {"data": {"shares": 10 * scale}})
    dcf = next(t for t in tools.build_extension_tools("valuation", None, request) if t.tool_id == tools.DCF_TOOL)
    assert "base_fcf" not in str(dcf.model_schema())
    with pytest.raises(ValidationError):
        dcf.invoke({"symbol": symbol, "base_fcf": 12.5})
    result = dcf.invoke({"symbol": symbol})
    assert result["base_fcf_cny"] == 100 * scale
    assert result["terminal_growth"] == 0.025
    assert result["value_per_share_cny"] == pytest.approx(result["equity_value_cny"] / (10 * scale))


@pytest.mark.parametrize("rate", [2.5, 1, -0.01])
def test_terminal_rate_must_be_decimal(rate):
    with pytest.raises(ValidationError):
        tools.DcfArgs(symbol="000001", terminal_growth_rate=rate)
