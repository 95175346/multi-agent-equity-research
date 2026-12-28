"""将已入库的 A 股财报整理为带时间口径的基本面证据。"""

from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from math import isfinite

from ..schemas.fundamentals import FundamentalMetric
from .dates import SHANGHAI

QUARTERS = ((3, 31), (6, 30), (9, 30), (12, 31))

INCOME_FIELDS = {
    "revenue": ("revenue", "oper_rev", "TOTAL_OPERATE_INCOME", "OPERATE_INCOME"),
    "net_income": ("n_income", "net_income", "NETPROFIT"),
    "net_profit_attributable": ("n_income_attr_p", "PARENT_NETPROFIT"),
    "operating_profit": ("operate_profit", "oper_profit", "OPERATE_PROFIT"),
    "selling_expense": ("sell_exp", "oper_exp", "SALE_EXPENSE"),
    "administrative_expense": ("admin_exp", "MANAGE_EXPENSE"),
}
BALANCE_FIELDS = {
    "total_assets": ("total_assets", "TOTAL_ASSETS"),
    "total_liabilities": ("total_liab", "TOTAL_LIABILITIES"),
    "equity_attributable": ("total_hldr_eqy_exc_min_int", "PARENT_EQUITY"),
    "current_assets": ("total_cur_assets", "TOTAL_CURRENT_ASSETS"),
    "current_liabilities": ("total_cur_liab", "TOTAL_CURRENT_LIAB"),
}
CASH_FIELDS = {
    "operating_cash_flow": ("n_cashflow_act", "NETCASH_OPERATE"),
    "investing_cash_flow": ("n_cashflow_inv_act", "NETCASH_INVEST"),
    "financing_cash_flow": ("n_cashflow_fin_act", "NETCASH_FINANCE"),
    "capital_expenditure": ("c_pay_acq_const_fiolta", "CONSTRUCT_LONG_ASSET"),
}
INDICATOR_FIELDS = {
    "roe": ("percent", ("roe", "净资产收益率(ROE)")),
    "debt_to_assets": ("percent", ("debt_to_assets", "资产负债率")),
    "gross_margin": ("percent", ("grossprofit_margin", "gross_margin", "毛利率")),
    "net_margin": ("percent", ("netprofit_margin", "销售净利率")),
    "expense_of_sales": ("percent", ("expense_of_sales", "期间费用率")),
    "current_ratio": ("ratio", ("current_ratio", "流动比率")),
    "quick_ratio": ("ratio", ("quick_ratio", "速动比率")),
    "asset_turnover": ("ratio", ("assets_turn", "总资产周转率")),
}
MATRIX_FIELDS = {
    "revenue": "营业总收入", "net_profit_attributable": "归母净利润",
    "operating_cash_flow": "经营现金流量净额",
}


def record_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    value = value.strip()
    if len(value) == 8 and value.isascii() and value.isdigit():
        value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
    try:
        return date.fromisoformat(value[:10] if "-" in value else value)
    except ValueError:
        return None


def cny_to_yi(value: float) -> Decimal:
    """按人民币元换算成亿元，只在展示时四舍五入。"""
    return (Decimal(str(value)) / 100_000_000).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return parsed if isfinite(parsed) else None


def _value(row: dict, fields: tuple[str, ...]) -> float | None:
    for field in fields:
        value = number(row.get(field))
        if value is not None:
            return value
    return None


def _period(row: dict) -> date | None:
    for field in ("end_date", "REPORT_DATE", "report_period", "report_date"):
        day = record_date(row.get(field))
        if day is not None and (day.month, day.day) in QUARTERS:
            return day
    return None


def _published(row: dict) -> date | None:
    return max(
        (day for field in ("ann_date", "f_ann_date", "NOTICE_DATE") if (day := record_date(row.get(field)))),
        default=None,
    )


def _observed(row: dict) -> date | None:
    value = row.get("updated_at") or row.get("created_at")
    if isinstance(value, datetime):
        value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return value.astimezone(SHANGHAI).date()
    return record_date(value)


def _amount(
    value: float,
    basis: str,
    period: date,
    published: date | None,
    observed: date | None,
) -> FundamentalMetric:
    return FundamentalMetric(
        value=value, unit="currency", currency="CNY", basis=basis,
        period_end=period, published_on=published, observed_on=observed,
    )


def _financial_dates(row: dict, stored: dict, as_of: date) -> tuple | None:
    period = _period(row)
    published = _published(row)
    observed = None if published else _observed(stored)
    available_on = published or observed
    if period is None or available_on is None or not period <= available_on <= as_of:
        return None
    return period, published, observed


def _rows(raw: dict, key: str) -> list[dict]:
    value = raw.get(key)
    if isinstance(value, dict):
        return [value] if value else []
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def financial_sections(snapshots: list[dict], periods: list[dict], as_of: date) -> dict:
    # 按数据源分组，只用同一数据源的报告期数据做差。
    collected = {name: defaultdict(dict) for name in ("snapshot", "statement", "cash")}

    def add(group: str, source: str, metric_name: str, metric: FundamentalMetric) -> None:
        series = collected[group][source].setdefault(metric_name, {})
        existing = series.get(metric.period_end)
        availability = metric.published_on or metric.observed_on
        if existing is None or availability > (existing.published_on or existing.observed_on):
            series[metric.period_end] = metric

    def add_amounts(group: str, source: str, row: dict, stored: dict, fields: dict, basis: str) -> None:
        dates = _financial_dates(row, stored, as_of)
        if not dates:
            return
        for name, aliases in fields.items():
            value = _value(row, aliases)
            if value is not None:
                add(group, source, name, _amount(value, basis, *dates))

    def consolidated(source: str, rows: list[dict]) -> list[dict]:
        # Tushare 还会返回单季度和母公司报表等其他口径。
        return [row for row in rows if str(row.get("report_type")) == "1"] if source == "tushare" else rows

    for stored in (*periods, *snapshots):
        source = stored.get("data_source") or stored.get("source")
        if source not in {"akshare", "tushare"}:
            continue
        raw = stored.get("raw_data") or {}
        if not isinstance(raw, dict):
            raw = {}
        income = consolidated(source, _rows(raw, "income_statement"))
        balance = consolidated(source, _rows(raw, "balance_sheet"))
        cash = consolidated(source, _rows(raw, "cashflow_statement") or _rows(raw, "cash_flow"))
        indicators = _rows(raw, "financial_indicators")
        for row in income:
            add_amounts("statement", source, row, stored, INCOME_FIELDS, "year_to_date")
        for row in balance:
            add_amounts("statement", source, row, stored, BALANCE_FIELDS, "report_snapshot")
            dates = _financial_dates(row, stored, as_of)
            if dates:
                for name, numerator, denominator, unit in (
                    ("debt_to_assets", "total_liabilities", "total_assets", "percent"),
                    ("current_ratio", "current_assets", "current_liabilities", "ratio"),
                ):
                    first = _value(row, BALANCE_FIELDS[numerator])
                    second = _value(row, BALANCE_FIELDS[denominator])
                    if first is not None and second is not None and second > 0:
                        add("snapshot", source, name, FundamentalMetric(
                            value=round(first / second * (100 if unit == "percent" else 1), 6),
                            unit=unit, basis="report_snapshot",
                            period_end=dates[0], published_on=dates[1], observed_on=dates[2],
                        ))
        for row in cash:
            add_amounts("cash", source, row, stored, CASH_FIELDS, "year_to_date")
        for row in indicators or ([stored] if source == "akshare" else []):
            dates = _financial_dates(row, stored, as_of)
            if dates:
                for name, (unit, aliases) in INDICATOR_FIELDS.items():
                    if source == "tushare" and name == "gross_margin":
                        aliases = ("grossprofit_margin",)
                    value = _value(row, aliases)
                    if value is not None:
                        add("snapshot", source, name, FundamentalMetric(
                            value=value, unit=unit, basis="report_snapshot",
                            period_end=dates[0], published_on=dates[1], observed_on=dates[2],
                        ))

        # AKShare 财务摘要中每行对应一个指标，每列对应一个报告期。
        # 仅作为指标快照使用，披露日期保留为未知。
        if source == "akshare":
            period = _period(stored)
            observed = _observed(stored)
            if period is None or observed is None or not period <= observed <= as_of:
                continue
            matrix = {}
            for row in _rows(raw, "main_indicators"):
                label = row.get("指标") or row.get("indicator")
                if isinstance(label, str) and label not in matrix:
                    value = _value(row, (period.strftime("%Y%m%d"), period.isoformat()))
                    if value is not None:
                        matrix[label] = value
            for name, (unit, aliases) in INDICATOR_FIELDS.items():
                value = _value(matrix, aliases)
                if value is not None:
                    metric = FundamentalMetric(
                        value=value,
                        unit=unit,
                        basis="report_snapshot",
                        period_end=period,
                        observed_on=observed,
                    )
                    add("snapshot", source, name, metric)
            for name, label in MATRIX_FIELDS.items():
                if label in matrix:
                    metric = _amount(
                        matrix[label], "report_snapshot", period, None, observed
                    )
                    add("snapshot", source, name, metric)

    sections = {}
    for group, providers in collected.items():
        if not providers:
            sections[group] = (None, None)
            continue
        source = max(providers, key=lambda name: (
            max(day for series in providers[name].values() for day in series), name == "tushare",
        ))
        series = providers[source]
        if group == "snapshot":
            latest = max(day for values in series.values() for day in values)
            data = {name: values[latest] for name, values in series.items() if latest in values}
        else:
            data = _period_series(series, group)
            if group == "cash" and source in collected["statement"]:
                income = _period_series(collected["statement"][source], "statement")
                for suffix, basis in (("", "year_to_date"), ("_single_quarter", "single_quarter")):
                    profits = {
                        metric.period_end: metric
                        for metric in income.get("net_profit_attributable" + suffix, [])
                    }
                    ratios = []
                    for cash in data.get("operating_cash_flow" + suffix, []):
                        profit = profits.get(cash.period_end)
                        if profit and profit.value > 0:
                            ratios.append(_derived(cash.value / profit.value, "ratio", basis, [cash, profit]))
                    if ratios:
                        data["operating_cash_flow_to_net_profit" + suffix] = ratios
        sections[group] = (source, data)
    return sections


def _period_series(series: dict, group: str) -> dict:
    periods = sorted({day for values in series.values() for day in values}, reverse=True)[:4]
    output = {}
    for name, values in series.items():
        output[name] = [values[day] for day in periods if day in values]
        for metric in output[name]:
            if metric.basis != "year_to_date":
                continue
            period = metric.period_end
            quarter = QUARTERS.index((period.month, period.day))
            previous = values.get(date(period.year, *QUARTERS[quarter - 1])) if quarter else None
            if quarter and previous is None:
                continue
            output.setdefault(f"{name}_single_quarter", []).append(_derived(
                metric.value - previous.value if previous else metric.value, "currency", "single_quarter",
                [metric, previous] if previous else [metric],
            ))

    if group == "cash":
        for suffix, basis in (("", "year_to_date"), ("_single_quarter", "single_quarter")):
            costs = {metric.period_end: metric for metric in output.get("capital_expenditure" + suffix, [])}
            for cash in output.get("operating_cash_flow" + suffix, []):
                cost = costs.get(cash.period_end)
                if cost and cost.value >= 0:
                    output.setdefault("free_cash_flow" + suffix, []).append(
                        _derived(cash.value - cost.value, "currency", basis, [cash, cost])
                    )
    return {name: values for name, values in output.items() if values}


def _derived(value: float, unit: str, basis: str, inputs: list[FundamentalMetric]) -> FundamentalMetric:
    published = [metric.published_on for metric in inputs]
    observed = [metric.observed_on for metric in inputs if metric.observed_on]
    return FundamentalMetric(
        value=round(value, 6), unit=unit, basis=basis, currency="CNY" if unit == "currency" else None,
        period_end=inputs[0].period_end,
        published_on=max(published) if all(published) else None,
        observed_on=max(day for day in (*published, *observed) if day) if observed else None,
    )
