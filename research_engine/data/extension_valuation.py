"""Dated AKShare valuation observations and comparisons for the valuation extension."""

from datetime import timedelta
from statistics import mean, median

from .akshare_runtime import call_akshare
from .company import AK_BASIC_SOURCE
from .dates import date_ranges
from .financial_evidence import number, record_date
from ..tools.ak_history import dated
from ..tools.akshare_v8 import serialized_v8_call


# Source columns in AKShare's stock_value_em response, expressed in CNY and shares.
COLUMNS = {
    "close": "当日收盘价",
    "pe": "PE(静)",
    "pe_ttm": "PE(TTM)",
    "pb": "市净率",
    "ps_ttm": "市销率",
    "pcf_ttm": "市现率",
    "peg": "PEG值",
    "market_cap_cny": "总市值",
    "shares": "总股本",
    "change_pct": "当日涨跌幅",
}
ALIASES = {
    "pe": "pe_ttm",
    "pb_mrq": "pb",
    "ps": "ps_ttm",
    "pcf": "pcf_ttm",
    "pe_ttm": "pe_ttm",
    "pb": "pb",
    "ps_ttm": "ps_ttm",
    "pcf_ttm": "pcf_ttm",
}


def valuation_series(database, symbol, cutoff):
    start = cutoff - timedelta(days=365 * 15)
    rows = {}
    for bounds in date_ranges(start, cutoff):
        query = {
            "symbol": symbol,
            "market": {"$in": ["CN", None]},
            "data_source": "akshare",
            "period": "daily",
            "trade_date": bounds,
        }
        for row in database["stock_daily_quotes"].find(query, {"trade_date": 1, **dict.fromkeys(COLUMNS, 1)}):
            day = record_date(row.get("trade_date"))
            if day is not None and start <= day <= cutoff:
                rows[day] = {k: v for k in COLUMNS if (v := number(row.get(k))) is not None}
    # A price-only cache has no historical multiples. AKShare can supply them for the same date.
    warning = ""
    source = "stock_daily_quotes/akshare"
    import akshare as ak

    try:
        frame = call_akshare(ak.stock_value_em, symbol=symbol)
        for row in frame.to_dict("records"):
            day = record_date(row.get("数据日期"))
            if day and start <= day <= cutoff:
                values = {k: v for k, col in COLUMNS.items() if (v := number(row.get(col))) is not None}
                rows.setdefault(day, {}).update(values)
        source += "+akshare/stock_value_em"
    except Exception as exc:
        warning = f"AKShare 历史估值接口失败（{type(exc).__name__}）"
    return rows, source, warning


def valuation_snapshot(series):
    rows, source, warning = series
    days = [
        day
        for day, row in rows.items()
        if any(row.get(k) is not None for k in ("pe", "pe_ttm", "pb", "ps_ttm", "pcf_ttm"))
    ]
    if not days:
        return {"status": "missing", "source": source, "reason": warning or "截止日内没有估值倍数"}
    day = max(days)
    return {"status": "available", "date": day, "data": dict(rows[day]), "source": source, "warning": warning}


def current_snapshot(database, symbol, series):
    """Use the snapshot close and only distributions already implemented by that day."""
    import akshare as ak

    snapshot = valuation_snapshot(series)
    if snapshot["status"] != "available":
        return snapshot
    day = snapshot["date"]
    data = snapshot["data"]
    for row in database["stock_basic_info"].find(
        {"code": symbol, **AK_BASIC_SOURCE}, {"name": 1, "industry": 1, "updated_at": 1, "last_sync": 1}
    ):
        observed = record_date(row.get("updated_at") or row.get("last_sync"))
        if observed and observed <= day:
            snapshot.update(name=row.get("name"), industry=row.get("industry"))
            break
    close = data.get("close")
    if not close or close <= 0:
        snapshot["dividend_warning"] = "缺少同日收盘价"
        return snapshot
    try:
        dividends = call_akshare(ak.stock_fhps_detail_em, symbol=symbol).to_dict("records")
    except Exception as exc:
        snapshot["dividend_warning"] = f"分红明细未取得（{type(exc).__name__}）"
        return snapshot
    payouts = {}
    for row in dividends:
        period = record_date(row.get("报告期"))
        ex_date = record_date(row.get("除权除息日"))
        announced = record_date(row.get("最新公告日期"))
        cash = number(row.get("现金分红-现金分红比例"))
        if (
            row.get("方案进度") == "实施分配"
            and period
            and ex_date
            and announced
            and period <= announced <= ex_date <= day
            and cash
            and cash > 0
        ):
            payouts[period, ex_date] = cash / 10
    if payouts:
        year = max(payouts)[0].year
        paid = sum(amount for (period, _), amount in payouts.items() if period.year == year)
        data["dividend_yield_pct"] = round(paid / close * 100, 4)
        snapshot["dividend_basis"] = {
            "source": "akshare/stock_fhps_detail_em",
            "report_year": year,
            "implemented_cash_per_share_cny": paid,
            "basis": "报告年度已实施税前每股分红 / 快照收盘价",
        }
    else:
        snapshot["dividend_warning"] = "截止日内没有可核实的已实施现金分红"
    return snapshot


def historical_percentiles(series, cutoff, lookback_years, metrics):
    rows, source, warning = series
    start = cutoff - timedelta(days=365 * lookback_years)
    result = {}
    for key in dict.fromkeys(name.strip().lower() for name in metrics.split(",") if name.strip()):
        field = ALIASES.get(key)
        if not field:
            result[key] = {"status": "unsupported_metric"}
            continue
        points = [
            (day, row[field]) for day, row in rows.items() if start <= day <= cutoff and row.get(field, 0) > 0
        ]
        if not points:
            result[key] = {"status": "no_data", "sample_count": 0}
            continue
        day, value = max(points)
        values = [v for _, v in points]
        result[key] = {
            "status": "available" if len(values) >= 60 else "insufficient_samples",
            "field": field,
            "sample_count": len(values),
            "current_date": day,
            "current_value": value,
            "min": min(values),
            "max": max(values),
            "median": median(values),
            "average": mean(values),
            "percentile": round(100 * sum(v <= value for v in values) / len(values), 4),
        }
    available = any(metric["status"] == "available" for metric in result.values())
    insufficient = [k for k, v in result.items() if v["status"] == "insufficient_samples"]
    if insufficient:
        warning = "；".join(
            filter(None, [warning, "、".join(insufficient) + " 有效样本不足 60 个，分位仅供参考"])
        )
    return {
        "status": "available" if available else "missing",
        "window_start": start,
        "window_end": cutoff,
        "lookback_years": lookback_years,
        "source": source,
        "data": result,
        "reason": warning or ("" if available else "窗内没有所选指标的样本"),
    }


def median_position(value, middle):
    if value is None or middle <= 0:
        return "无法比较"
    if value < 0.8 * middle:
        return "低于中位数超过20%"
    if value > 1.2 * middle:
        return "高于中位数超过20%"
    if value == middle:
        return "等于中位数"
    return "接近中位数，略低" if value < middle else "接近中位数，略高"


def peer_comparison(database, symbol, snapshot, top_n):
    """Rank dated AKShare peers by capitalization, or use a matching industry median."""
    if snapshot["status"] != "available":
        return snapshot
    day = snapshot["date"]
    observed_cutoff = day.isoformat()
    members = {}
    query_industry = None
    projection = {"code": 1, "name": 1, "industry": 1, "industry_source": 1, "updated_at": 1, "last_sync": 1}
    # A current directory cannot establish a stock's historical industry membership.
    for row in database["stock_basic_info"].find({"code": symbol, **AK_BASIC_SOURCE}, projection):
        observed = record_date(row.get("updated_at") or row.get("last_sync"))
        if observed and observed <= day and row.get("industry") and row.get("industry_source"):
            query_industry = row["industry"]
            query = {
                "industry": row["industry"],
                "industry_source": row["industry_source"],
                **AK_BASIC_SOURCE,
            }
            for peer in database["stock_basic_info"].find(query, projection):
                stamp = record_date(peer.get("updated_at") or peer.get("last_sync"))
                if stamp and stamp <= day:
                    members[peer["code"]] = peer.get("name")
            break
    quotes_by_symbol = {}
    if members:
        query = {
            "symbol": {"$in": list(members)},
            "data_source": "akshare",
            "period": "daily",
            "trade_date": {"$in": [observed_cutoff, day.strftime("%Y%m%d")]},
        }
        for row in database["stock_daily_quotes"].find(
            query, {"symbol": 1, "total_mv": 1, "pb": 1, "pe_ttm": 1, "pct_chg": 1, "turnover_rate": 1}
        ):
            cap = number(row.get("total_mv"))
            if cap and cap > 0:
                quotes_by_symbol[row["symbol"]] = {
                    "symbol": row["symbol"],
                    "name": members[row["symbol"]],
                    "total_mv_亿元": cap,
                    "pe_ttm": number(row.get("pe_ttm")),
                    "pb": number(row.get("pb")),
                    "change_pct": number(row.get("pct_chg")),
                    "turnover_rate_pct": number(row.get("turnover_rate")),
                }
    if symbol in quotes_by_symbol and len(quotes_by_symbol) > 1:
        quotes = sorted(quotes_by_symbol.values(), key=lambda q: (-q["total_mv_亿元"], q["symbol"]))
        target = quotes_by_symbol[symbol]
        stats = {}
        for metric in ("pe_ttm", "pb"):
            values = [q[metric] for q in quotes if q[metric] is not None]
            if not values:
                continue
            middle = median(values)
            stats[metric] = {"median": middle, "mean": mean(values), "sample_count": len(values)}
            stats[metric]["target_position"] = median_position(target[metric], middle)
        return {
            "status": "available",
            "date": day,
            "source": "stock_daily_quotes/akshare",
            "universe": "具有当日市值及可核实行业的缓存样本",
            "count": len(quotes),
            "industry": query_industry,
            "target": target,
            "market_cap_rank": quotes.index(target) + 1,
            "statistics": stats,
            "top": quotes[:top_n],
        }
    import akshare as ak

    changes = dated(
        call_akshare(
            serialized_v8_call,
            ak.stock_industry_change_cninfo,
            symbol=symbol, start_date="19900101", end_date=day.strftime("%Y%m%d"),
        ),
        "变更日期",
        "1990-01-01",
        day,
    )
    if not changes.empty:
        changes = changes[changes["证券代码"].astype(str).str.zfill(6) == symbol]
    if not changes.empty and snapshot["data"].get("pe") is not None:
        stats = dated(
            call_akshare(serialized_v8_call, ak.stock_industry_pe_ratio_cninfo, date=day.strftime("%Y%m%d")),
            "变动日期", day, day)
        for _, row in stats.iterrows():
            group = changes[changes["分类标准"] == row["行业分类"]]
            if group.empty or group.iloc[-1]["行业编码"] != row["行业编码"]:
                continue
            benchmark = number(row["静态市盈率-中位数"])
            if benchmark is not None:
                return {
                    "status": "available",
                    "date": day,
                    "source": "AKShare/巨潮行业市盈率",
                    "industry": row["行业名称"],
                    "target_static_pe": snapshot["data"]["pe"],
                    "target_position": median_position(snapshot["data"]["pe"], benchmark),
                    "industry_static_pe_median": benchmark,
                    "industry_static_pe_mean": number(row.get("静态市盈率-算术平均")),
                    "sample_count": number(row.get("纳入计算公司数量")),
                    "coverage": "个股排名缺失，仅比较同日静态PE。median 为中位数，mean 为算术平均数。",
                }
    return {"status": "missing", "reason": "同日行业排名和可比估值基准均缺失"}
