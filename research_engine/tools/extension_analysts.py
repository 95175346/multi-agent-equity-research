"""AKShare evidence scoped to one stock and one analysis date."""

from datetime import date, datetime
from functools import lru_cache

from pydantic import BaseModel, ConfigDict, Field

from ..data.dates import SHANGHAI, stable_quote_cutoff
from ..data.extension_valuation import (
    current_snapshot,
    historical_percentiles,
    peer_comparison,
    valuation_series,
    valuation_snapshot,
)
from ..data.akshare_runtime import call_akshare
from ..data.financial_evidence import (
    BALANCE_FIELDS,
    CASH_FIELDS,
    INCOME_FIELDS,
    _financial_dates,
    _rows,
    _value,
    cny_to_yi,
    number,
    record_date,
)
from .akshare_v8 import serialized_v8_call
from .base import ResearchTool


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ChipArgs(Arguments):
    ticker: str
    trade_date: date


class PeerArgs(ChipArgs):
    top_n: int = Field(default=10, ge=1, le=100)


class SymbolArgs(Arguments):
    symbol: str


class HistoryArgs(SymbolArgs):
    metrics: str = "pe_ttm,pb,ps_ttm"
    lookback_years: int = Field(default=5, ge=1, le=15)
    as_of_date: date | None = None


class DcfArgs(SymbolArgs):
    growth_rate: float | None = Field(default=None, gt=-1, le=1)
    wacc: float | None = Field(default=None, gt=0, le=1)
    terminal_growth_rate: float = Field(default=0.025, ge=0, lt=1, description="永续增长率为小数，例如 2.5% 填 0.025")
    forecast_years: int = Field(default=5, ge=3, le=10)


CHIP_TOOL = "get_chip_distribution"
PEER_TOOL = "get_peer_comparison"
DCF_TOOL = "get_dcf_valuation"
VALUATION_TOOLS = (
    PEER_TOOL,
    "get_historical_valuation_percentile_tool",
    DCF_TOOL,
    "get_current_valuation_snapshot_tool",
)


def missing(reason):
    return {"status": "missing", "reason": reason}


def chip_data(symbol, cutoff):
    import akshare as ak

    rows = call_akshare(serialized_v8_call, ak.stock_cyq_em, symbol=symbol, adjust="").to_dict("records")
    dated = [(day, row) for row in rows if (day := record_date(row.get("日期"))) and day <= cutoff]
    if not dated:
        return missing("AKShare 筹码窗口内没有截止日前的记录")
    day, row = max(dated, key=lambda pair: pair[0])
    values = {}
    for key in (
        "获利比例",
        "平均成本",
        "90成本-低",
        "90成本-高",
        "90集中度",
        "70成本-低",
        "70成本-高",
        "70集中度",
    ):
        value = number(row.get(key))
        if value is not None:
            if key == "获利比例" or "集中度" in key:
                values[key + "(%)"] = round(value * 100 if value <= 1 else value, 4)
            else:
                values[key + "(元)"] = value
    if not values:
        return missing("筹码记录缺少有效数值")
    return {"status": "available", "source": "akshare/stock_cyq_em", "date": day, "data": values}


def exchange_for(symbol):
    if symbol.startswith(("4", "8", "92")):
        return "BJ"
    return "SH" if symbol.startswith(("6", "9")) else "SZ"


def annual_accounts(db, symbol, cutoff, warnings):
    import akshare as ak

    accounts = {}
    fields = {
        "income_statement": {
            **INCOME_FIELDS,
            "net_profit_attributable": ("net_profit", "n_income_attr_p", "PARENT_NETPROFIT"),
        },
        "balance_sheet": {**BALANCE_FIELDS, "debt_to_assets": ("debt_to_assets",)},
        "cashflow_statement": {
            **CASH_FIELDS,
            "capital_expenditure": ("capex", *CASH_FIELDS["capital_expenditure"]),
        },
    }

    excluded_revisions = set()

    def merge(row, stored, aliases):
        dates = _financial_dates(row, stored, cutoff)
        revised = record_date(row.get("UPDATE_DATE"))
        if not dates or dates[0].month != 12:
            return
        if revised and revised > cutoff:
            excluded_revisions.add(dates[0].year)
            return
        observed = max(dates[1] or dates[2], revised or dates[0])
        for key, names in aliases.items():
            value = _value(row, names)
            if value is None:
                continue
            account = accounts.setdefault(dates[0], {})
            if key not in account or observed >= account[key][0]:
                account[key] = (observed, value)

    projection = dict.fromkeys(
        (
            "raw_data",
            "updated_at",
            "created_at",
            "report_period",
            "report_date",
            "end_date",
            "UPDATE_DATE",
            "ann_date",
            "f_ann_date",
        ),
        1,
    )
    for table_fields in fields.values():
        for names in table_fields.values():
            projection.update(dict.fromkeys(names, 1))
    for collection in ("stock_financial_periods", "stock_financial_data"):
        for stored in db[collection].find({"data_source": "akshare", "symbol": symbol}, projection):
            raw = stored.get("raw_data") or {}
            for table, aliases in fields.items():
                merge(stored, stored, aliases)
                rows = _rows(raw, table)
                if table == "cashflow_statement" and not rows:
                    rows = _rows(raw, "cash_flow")
                for row in rows:
                    merge(row, stored, aliases)

    providers = {
        "income_statement": (ak.stock_profit_sheet_by_yearly_em, ("revenue",)),
        "balance_sheet": (ak.stock_balance_sheet_by_yearly_em, ("total_assets", "total_liabilities")),
        "cashflow_statement": (
            ak.stock_cash_flow_sheet_by_yearly_em,
            ("operating_cash_flow", "capital_expenditure"),
        ),
    }
    for table, (fetch, required) in providers.items():
        years = sorted(accounts, reverse=True)[:5]
        if len(years) == 5 and all(set(required) <= accounts[year].keys() for year in years):
            continue
        try:
            rows = call_akshare(fetch, symbol=exchange_for(symbol) + symbol).to_dict("records")
        except Exception as exc:
            warnings.append(f"{table} 年报接口失败（{type(exc).__name__}）")
            continue
        for row in rows:
            merge(row, {}, fields[table])
    if excluded_revisions:
        years = "、".join(map(str, sorted(excluded_revisions)))
        warnings.append(f"{years} 年报有明细在截止日后更新，已排除这些版本")
    return {
        day: {key: entry[1] for key, entry in accounts[day].items()}
        for day in sorted(accounts, reverse=True)[:5]
    }


def dcf_display_amounts(result: dict) -> dict[str, str]:
    """只换算 DCF 总额。每股价值、股本和比率沿用原单位。"""
    amounts = {
        "基期自由现金流": result.get("base_fcf_cny"),
        "负债调整额": result.get("debt_adjustment_cny"),
    }
    scenarios = result.get("scenarios") or {}
    for key, label in (("base", "基准"), ("bull", "乐观"), ("bear", "悲观")):
        scenario = result if key == "base" else scenarios.get(key, {})
        amounts[label + "企业价值"] = scenario.get("enterprise_value_cny")
        amounts[label + "股权价值"] = scenario.get("equity_value_cny")

    display = {}
    for label, value in amounts.items():
        if value is None:
            continue
        yi = cny_to_yi(value)
        # 小额换算后若会显示为零，仍引用原始元值。
        display[label] = f"{value}元" if value != 0 and yi == 0 else f"{yi}亿元"
    return display


def discounted_cash_flow(
    accounts, growth_rate, wacc, terminal_growth_rate, forecast_years, base_fcf, *, quote=None
):
    if len(accounts) < 2:
        return missing(f"截止日内可核实的 AKShare 年报仅 {len(accounts)} 期，至少需要两期")
    day = max(accounts)
    latest = accounts[day]
    operating = latest.get("operating_cash_flow")
    capex = latest.get("capital_expenditure")
    free = operating - capex if operating is not None and capex is not None else None
    profit = latest.get("net_profit_attributable", latest.get("net_income"))
    candidates = (
        ("参数假设", base_fcf) if base_fcf is not None else ("经营现金流减资本开支", free),
        ("经营现金流代理", operating),
        ("净利润的70%代理", (profit or 0) * 0.7),
    )
    for basis, fcf in candidates:
        if fcf is not None and fcf > 0:
            break
    else:
        return missing("没有正的基期现金流或利润代理值")
    warnings = []
    revenue = [accounts[d]["revenue"] for d in sorted(accounts) if accounts[d].get("revenue", 0) > 0]
    growth = [current / previous - 1 for previous, current in zip(revenue, revenue[1:])]
    g = growth_rate
    if g is None:
        average = sum(growth) / len(growth) if growth else 0.03
        g = max(0.03, min(0.25, average))
        if not growth:
            warnings.append("营收样本不足，采用默认增长率 3%")
        elif g != average:
            warnings.append(f"历史平均增长率 {average:.2%} 超出范围，按 {g:.2%} 计算")
    assets = latest.get("total_assets") or 0
    debt = latest.get("total_liabilities")
    weight = latest.get("debt_to_assets")
    if weight is None:
        weight = debt / assets if assets > 0 and debt is not None else 0.4
        if wacc is None and (not assets or debt is None):
            warnings.append("负债率缺失，按默认债权权重 40% 估计折现率")
    elif weight > 1:
        weight /= 100
    rate = wacc if wacc is not None else min(0.20, max(0.05, (1 - weight) * 0.095 + weight * 0.03))
    terminal = terminal_growth_rate / 100 if terminal_growth_rate > 1 else terminal_growth_rate
    if rate <= terminal:
        return missing("折现率必须高于永续增长率")
    quote = quote or {}
    shares = quote.get("shares")
    close = quote.get("close")
    market_cap = quote.get("market_cap_cny")
    if not shares and market_cap and market_cap > 0 and close and close > 0:
        shares = market_cap / close

    def scenario(growth, discount):
        if discount <= terminal:
            return {"reason": "折现率不高于永续增长率", "per_share_value": None}
        factor = (1 + growth) / (1 + discount)
        present = [fcf * factor**year for year in range(1, forecast_years + 1)]
        enterprise = sum(present) + present[-1] * (1 + terminal) / (discount - terminal)
        equity = enterprise - debt if debt is not None else None
        per_share = equity / shares if equity is not None and shares and shares > 0 else None
        upside = (per_share / close - 1) * 100 if per_share is not None and close and close > 0 else None
        return {
            "enterprise_value_cny": enterprise,
            "equity_value_cny": equity,
            "per_share_value": per_share,
            "upside_pct": upside,
        }

    base = scenario(g, rate)
    scenarios = {"base": base, "bull": scenario(g * 1.3, rate * 0.7), "bear": scenario(g * 0.7, rate * 1.3)}
    rates = [rate - 0.01, rate, rate + 0.01]
    growths = [g - 0.01, g, g + 0.01]
    matrix = [[scenario(growth, discount)["per_share_value"] for growth in growths] for discount in rates]
    result = {
        "status": "available",
        "source": "akshare/annual_statements",
        "period_end": day,
        "fcf_basis": basis,
        "base_fcf_cny": fcf,
        "growth_rate": g,
        "wacc": rate,
        "terminal_growth": terminal,
        "years": forecast_years,
        "years_available": len(accounts),
        "growth_source": "参数假设" if growth_rate is not None else "历史营收增长率均值",
        "wacc_source": "参数假设" if wacc is not None else "按债权与股权权重估算",
        "warnings": warnings,
        "debt_adjustment_cny": debt,
        "enterprise_value_cny": base["enterprise_value_cny"],
        "equity_value_cny": base["equity_value_cny"],
        "value_per_share_cny": base["per_share_value"],
        "upside_pct": base["upside_pct"],
        "current_price": close,
        "shares": shares,
        "debt_basis": "年报总负债代理" if debt is not None else "缺少总负债",
        "scenarios": scenarios,
        "sensitivity": {"wacc_range": rates, "growth_range": growths, "matrix": matrix},
        "limitation": "企业价值情景估算；金融企业的现金流和负债口径限制该方法的解释力。",
    }
    result["amounts_display"] = dcf_display_amounts(result)
    return result


def build_extension_tools(role, database, request, *, demo=False):
    symbol = request.symbol
    cutoff = stable_quote_cutoff(request.requested_date, datetime.now(SHANGHAI))

    @lru_cache(maxsize=1)
    def series():
        return valuation_series(database, symbol, cutoff)

    @lru_cache(maxsize=1)
    def snapshot():
        return current_snapshot(database, symbol, series())

    @lru_cache(maxsize=1)
    def statements():
        warnings = []
        return annual_accounts(database, symbol, cutoff, warnings), warnings

    def dcf(**args):
        accounts, warnings = statements()
        current = valuation_snapshot(series())
        # Never let a generated per-share estimate override a company-wide cash flow.
        result = discounted_cash_flow(accounts, base_fcf=None, quote=current.get("data"), **args)
        result.setdefault("warnings", []).extend(warnings)
        if result["status"] == "available":
            result["price_date"] = current.get("date")
            if result["value_per_share_cny"] is None:
                result["warnings"].append("缺少可核实的总负债或股本，每股价值不可用")
        return result

    def bind(name, desc, schema, read):
        def scoped(**args):
            ticker = args.pop("ticker", None) or args.pop("symbol", None)
            day = args.pop("trade_date", None) or args.pop("as_of_date", None)
            exchange = exchange_for(symbol)
            aliases = {symbol, f"{symbol}.{exchange}", f"{exchange}{symbol}", f"{exchange}.{symbol}"}
            if ticker.strip().upper() not in aliases or (day is not None and day != request.requested_date):
                raise ValueError("工具请求与当前任务的股票或分析日不符")
            if demo:
                return missing("离线演示未请求真实行情")
            return read(**args)

        return ResearchTool(tool_id=name, description=desc, arguments_model=schema, function=scoped)

    if role == "chip":
        return [
            bind(
                CHIP_TOOL,
                "按任务日期读取A股筹码成本区间、获利比例与集中度。",
                ChipArgs,
                lambda: chip_data(symbol, cutoff),
            )
        ]
    return [
        bind(
            VALUATION_TOOLS[0],
            "同一行业、交易日及指标的同行估值比较。",
            PeerArgs,
            lambda top_n: peer_comparison(database, symbol, valuation_snapshot(series()), top_n),
        ),
        bind(
            VALUATION_TOOLS[1],
            "截至分析日的历史估值百分位（0到100）。",
            HistoryArgs,
            lambda metrics, lookback_years: historical_percentiles(series(), cutoff, lookback_years, metrics),
        ),
        bind(DCF_TOOL, "基期自由现金流由年报自动计算。增长率、折现率与永续增长率均使用小数。", DcfArgs, dcf),
        bind(
            VALUATION_TOOLS[3],
            "截至分析日的估值快照。pe 为静态市盈率，pe_ttm 为滚动市盈率，二者不能混用。",
            SymbolArgs,
            snapshot,
        ),
    ]
