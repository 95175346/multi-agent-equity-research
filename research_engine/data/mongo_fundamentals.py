"""为独立基本面分析师只读查询共享 MongoDB 集合。"""

from datetime import date, datetime, timedelta
from statistics import median

from pymongo.database import Database
from pymongo.errors import PyMongoError

from ..schemas.fundamentals import (
    CompanyProfile,
    FundamentalMetric,
    FundamentalsEvidence,
    FundamentalsRequest,
    PeerValuation,
)
from .akshare_runtime import call_akshare
from .company import AK_BASIC_SOURCE
from .dates import SHANGHAI, date_ranges, stable_quote_cutoff
from .financial_evidence import financial_sections, number, record_date


_BASICS = "stock_basic_info"
_SNAPSHOTS = "stock_financial_data"
_PERIODS = "stock_financial_periods"
_DAILY = "stock_daily_quotes"
_VALUATION_FIELDS = ("pe", "pe_ttm", "pb", "ps_ttm")
_QUOTE_FIELDS = {"_id": 0, "symbol": 1, "trade_date": 1, "data_source": 1,
                 **{name: 1 for name in _VALUATION_FIELDS}}


def _section(source: str, data, missing_reason: str) -> dict:
    if data:
        return {"status": "available", "source": source, "data": data}
    return {"status": "missing", "source": source, "reason": missing_reason}


def _query_error(source: str) -> dict:
    return {"status": "error", "source": source, "reason": f"{source} 查询失败"}


def _company(database: Database, symbol: str, as_of: date) -> tuple[dict, dict]:
    projection = {key: 1 for key in ("name", "company_name", "industry", "industry_source", "market",
                                     "list_date", "area", "source", "data_source")}
    with database[_BASICS].find({"code": symbol, **AK_BASIC_SOURCE}, projection) as cursor:
        rows = list(cursor)
    # 存在多来源缓存时，优先使用项目统一映射的行业分类。
    rows.sort(key=lambda row: (
        row.get("industry_source") != "system_industry_mapping",
        not bool(row.get("industry")), str(row.get("source") or ""),
    ))
    for row in rows:
        listed = record_date(row.get("list_date"))
        if listed and listed > as_of:
            continue
        values = {
            "name": row.get("name") or row.get("company_name"), "industry": row.get("industry"),
            "board": row.get("market"), "area": row.get("area"),
        }
        clean = {key: val.strip() for key, val in values.items()
                 if isinstance(val, str) and val.strip() not in {"", "N/A", "未知", "--"}}
        if clean or listed:
            source = row.get("source") or row.get("data_source")
            return _section(f"{_BASICS}/{source}" if source else _BASICS,
                            CompanyProfile(listed_on=listed, **clean), ""), row
    return _section(_BASICS, None, "未找到可用的本地公司概况"), {}


def _read_financials(database: Database, symbol: str, as_of: date) -> tuple[dict, dict, dict]:
    query = {"symbol": symbol, "market": {"$in": ["CN", None]}, "data_source": "akshare"}
    snapshots = []
    periods = []
    failed = []
    for collection, rows in ((_PERIODS, periods), (_SNAPSHOTS, snapshots)):
        try:
            with database[collection].find(query, {"_id": 0}) as cursor:
                rows.extend(cursor)
        except PyMongoError:
            rows.clear()
            failed.append(collection)
    groups = financial_sections(snapshots, periods, as_of)
    sections = []
    for group, label in (("snapshot", "财务摘要"), ("statement", "财报明细"), ("cash", "现金流明细")):
        provider, data = groups[group]
        collections = "+".join(name for name in (_PERIODS, _SNAPSHOTS) if name not in failed)
        reason = f"请求日内没有可核实的本地{label}，可能缺少原始数据、披露日或可确认的入库时间"
        section = _section(f"{collections}/{provider}" if provider else collections, data, reason)
        if failed and not data:
            section = _query_error("+".join(failed))
        elif failed:
            section["reason"] = f"部分财务来源查询失败：{'+'.join(failed)}"
        sections.append(section)
    return tuple(sections)


def _valuations(database: Database, symbol: str, cutoff: date) -> tuple[dict, dict, str | None, dict]:
    start = date.fromordinal(max(1, cutoff.toordinal() - 365 * 3))
    query = {"symbol": symbol, "market": {"$in": ["CN", None]}, "period": "daily", "data_source": "akshare",
             "$or": [{name: {"$gt": 0}} for name in _VALUATION_FIELDS]}
    series: dict[str, dict[date, float]] = {}
    origin = f"{_DAILY}/akshare"

    def add(day, row):
        if day is not None and start <= day <= cutoff:
            for name in _VALUATION_FIELDS:
                value = number(row.get(name))
                if value is not None and value > 0:
                    series.setdefault(name, {}).setdefault(day, value)

    for date_range in date_ranges(start, cutoff):
        with database[_DAILY].find({**query, "trade_date": date_range}, _QUOTE_FIELDS) as cursor:
            for row in cursor:
                if row.get("data_source") == "akshare":
                    add(record_date(row.get("trade_date")), row)
    if not series:
        import akshare as ak

        origin = "akshare/stock_value_em"
        fields = {"pe": "PE(静)", "pe_ttm": "PE(TTM)", "pb": "市净率", "ps_ttm": "市销率"}
        try:
            frame = call_akshare(ak.stock_value_em, symbol=symbol)
            for row in frame.to_dict("records"):
                add(record_date(row.get("数据日期")), {key: row.get(col) for key, col in fields.items()})
        except Exception as exc:
            error = {"status": "error", "source": origin, "reason": f"历史估值查询失败（{type(exc).__name__}）"}
            return error, error, None, {}
    if not series:
        return (_section(origin, None, "截止日前没有有效的 AKShare 估值记录"),
                _section(origin, None, "缺少可核实的历史估值序列"), None, {})
    latest = {}
    historical = {}
    for name, points in series.items():
        day = max(points)
        value = points[day]
        latest[name] = FundamentalMetric(value=value, unit="multiple", basis="daily_snapshot", actual_data_date=day)
        if len(points) >= 60:
            historical[name] = FundamentalMetric(
                value=round(sum(item <= value for item in points.values()) / len(points) * 100, 4),
                unit="percent", basis="historical_percentile", actual_data_date=day,
                window_start=min(points), sample_count=len(points),
            )
    return (
        _section(origin, latest, ""),
        _section(origin, historical, "没有指标达到 60 个有效交易日样本，无法计算历史分位"),
        "akshare", latest,
    )


def _peer_valuations(database: Database, symbol: str, company: dict, source: str, latest: dict) -> dict:
    industry = company.get("industry")
    taxonomy = company.get("industry_source")
    classification = {**AK_BASIC_SOURCE, "industry": industry, "code": {"$ne": symbol}}
    if taxonomy:
        classification["industry_source"] = taxonomy
    else:
        basic_source = company.get("source") or company.get("data_source")
        if not basic_source:
            return _section(_BASICS, None, "公司行业标签缺少可核实的分类来源")
        classification.update({"source": basic_source, "industry_source": None})
    peer_codes = set()
    with database[_BASICS].find(classification, {"_id": 0, "code": 1}) as cursor:
        for row in cursor:
            code = row.get("code")
            if isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit() and code != symbol:
                peer_codes.add(code)
    if not peer_codes:
        return _section(_BASICS, None, "相同行业分类来源下未找到同行股票")

    dates = {metric.actual_data_date for metric in latest.values()}
    query = {
        "symbol": {"$in": sorted(peer_codes)}, "trade_date": {"$in": [value for day in sorted(dates)
                                                                    for value in (day.isoformat(), day.strftime("%Y%m%d"))]},
        "period": "daily", "market": {"$in": ["CN", None]}, "data_source": source,
        "$or": [{name: {"$gt": 0}} for name in latest],
    }
    by_symbol: dict[str, dict[str, FundamentalMetric]] = {}
    with database[_DAILY].find(query, _QUOTE_FIELDS).sort("trade_date", 1) as cursor:
        for row in cursor:
            day = record_date(row.get("trade_date"))
            for name, benchmark in latest.items():
                value = number(row.get(name))
                if day == benchmark.actual_data_date and value is not None and value > 0:
                    by_symbol.setdefault(row["symbol"], {}).setdefault(name, FundamentalMetric(
                        value=value, unit="multiple", basis="peer_snapshot", actual_data_date=day,
                    ))
    origin = f"{_BASICS}+{_DAILY}/{source}"
    if not by_symbol:
        return _section(origin, None, "同一数据源和交易日没有可比较的同行估值")
    medians = {}
    for name, metric in latest.items():
        values = [row[name].value for row in by_symbol.values() if name in row]
        if values:
            medians[name] = FundamentalMetric(
                value=median(values), unit="multiple", basis="peer_snapshot",
                actual_data_date=metric.actual_data_date, sample_count=len(values),
            )
    # 用全部有效同行样本计算中位数，只返回少量个股作为示例。
    examples = dict(sorted(by_symbol.items())[:5])
    return _section(origin, PeerValuation(industry=industry, industry_medians=medians, by_symbol=examples), "")


def read_fundamentals_evidence(
    database: Database, request: FundamentalsRequest, *, now: datetime | None = None,
) -> FundamentalsEvidence:
    now = now or datetime.now(SHANGHAI)
    as_of = min(request.requested_date, now.astimezone(SHANGHAI).date())
    cutoff = stable_quote_cutoff(request.requested_date, now)
    symbol = request.symbol
    company = {}
    try:
        company_section, company = _company(database, symbol, as_of)
    except PyMongoError:
        company_section = _query_error(_BASICS)
    snapshot, statements, cash = _read_financials(database, symbol, as_of)
    source, latest = None, {}
    try:
        valuation, history, source, latest = _valuations(database, symbol, cutoff)
    except PyMongoError:
        valuation = history = _query_error(_DAILY)
    if company.get("industry") and source:
        try:
            peers = _peer_valuations(database, symbol, company, source, latest)
        except PyMongoError:
            peers = _query_error(f"{_BASICS}+{_DAILY}")
    else:
        peers = {"status": "not_attempted", "reason": "缺少行业分类或目标股票有效估值日期，无法建立同行比较"}
    return FundamentalsEvidence(
        symbol=symbol, requested_date=request.requested_date, valuation_cutoff_date=cutoff,
        company=company_section, financial_snapshot=snapshot, quarterly_statement=statements, cash_flow=cash,
        valuation_snapshot=valuation, historical_valuation=history, peer_comparison=peers,
    )
