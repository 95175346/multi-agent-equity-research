"""Populate an independent MongoDB database from AKShare for one stock/date.

The script is intentionally focused on the data consumed by the research engine:
company profile, daily quotes and valuation series, financial summary, optional
annual statements, and stock news. Failures are recorded per source so a partial
dataset can still be inspected and retried.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from typing import Any
from zoneinfo import ZoneInfo

import akshare as ak
from bson import json_util
from pymongo import MongoClient, UpdateOne

from research_engine.data.akshare_runtime import call_akshare
from research_engine.persistence.indexes import ensure_indexes
from research_engine.settings import get_settings, validate_runtime_settings

CN = ZoneInfo("Asia/Shanghai")


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def _date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None:
        return None
    text = str(value).strip().replace("/", "-")
    if len(text) == 8 and text.isdigit():
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _market_prefix(symbol: str) -> str:
    if symbol.startswith(("5", "6", "9")):
        return "sh"
    if symbol.startswith(("4", "8")):
        return "bj"
    return "sz"


def _records(frame) -> list[dict[str, Any]]:
    if frame is None or getattr(frame, "empty", True):
        return []
    return frame.to_dict("records")


def _upsert_many(database, collection: str, documents: list[dict[str, Any]], key_fields: tuple[str, ...]) -> int:
    if not documents:
        return 0
    operations = []
    for document in documents:
        query = {field: document.get(field) for field in key_fields}
        operations.append(UpdateOne(query, {"$set": document}, upsert=True))
    result = database[collection].bulk_write(operations, ordered=False)
    return int(result.upserted_count + result.modified_count)


def _company_document(symbol: str, observed_utc: datetime) -> tuple[dict[str, Any] | None, list[str]]:
    warnings = []
    info: dict[str, Any] = {}
    profile: dict[str, Any] = {}
    try:
        frame = call_akshare(ak.stock_individual_info_em, symbol=symbol)
        rows = _records(frame)
        columns = list(rows[0].keys()) if rows else []
        if len(columns) >= 2:
            info = {str(row.get(columns[0])): row.get(columns[1]) for row in rows}
        else:
            info = {str(row.get("item") or row.get("项目")): row.get("value") or row.get("值") for row in rows}
    except Exception as exc:
        warnings.append(f"stock_individual_info_em:{type(exc).__name__}")
    if not (info.get("行业") or info.get("股票简称") or info.get("名称")):
        try:
            rows = _records(call_akshare(ak.stock_profile_cninfo, symbol=symbol))
            profile = rows[0] if rows else {}
        except Exception as exc:
            warnings.append(f"stock_profile_cninfo:{type(exc).__name__}")
    name = (
        info.get("股票简称") or info.get("名称") or info.get("股票名称")
        or profile.get("A股简称") or profile.get("公司名称")
    )
    if not name:
        try:
            all_names = _records(call_akshare(ak.stock_info_a_code_name))
            row = next((item for item in all_names if str(item.get("code") or "").zfill(6) == symbol), None)
            if row:
                name = row.get("name")
        except Exception as exc:
            warnings.append(f"stock_info_a_code_name:{type(exc).__name__}")
    if not info and not name and not profile:
        return None, warnings
    listed = _date(info.get("上市时间") or info.get("上市日期") or profile.get("上市日期"))
    industry = info.get("行业") or profile.get("所属行业")
    document = {
        "code": symbol,
        "symbol": symbol,
        "name": name,
        "company_name": profile.get("公司名称") or name,
        "industry": industry,
        "industry_source": "akshare" if industry else None,
        "market": "CN",
        "list_date": listed.isoformat() if listed else None,
        "area": info.get("地区"),
        "source": "akshare",
        "data_source": "akshare",
        "updated_at": observed_utc,
        "created_at": observed_utc,
    }
    return document, warnings


def _market_documents(symbol: str, start: date, analysis_date: date, observed_utc: datetime, name: str | None) -> tuple[list[dict[str, Any]], list[str]]:
    warnings = []
    history_by_day: dict[date, dict[str, Any]] = {}
    try:
        frame = call_akshare(
            ak.stock_zh_a_hist,
            symbol=symbol,
            period="daily",
            start_date=start.strftime("%Y%m%d"),
            end_date=analysis_date.strftime("%Y%m%d"),
            adjust="qfq",
        )
        for row in frame.to_dict("records"):
            day = _date(row.get("日期") or row.get("date"))
            if day is None or day > analysis_date:
                continue
            history_by_day[day] = {
                "open": _number(row.get("开盘", row.get("open"))),
                "high": _number(row.get("最高", row.get("high"))),
                "low": _number(row.get("最低", row.get("low"))),
                "close": _number(row.get("收盘", row.get("close"))),
                "volume": _number(row.get("成交量", row.get("volume"))),
                "amount": _number(row.get("成交额", row.get("amount"))),
                "amplitude": _number(row.get("振幅", row.get("amplitude"))),
                "pct_chg": _number(row.get("涨跌幅", row.get("pct_chg"))),
                "change": _number(row.get("涨跌额", row.get("change"))),
                "turnover_rate": _number(row.get("换手率", row.get("turnover_rate"))),
            }
    except Exception as exc:
        warnings.append(f"stock_zh_a_hist:{type(exc).__name__}")
    if not history_by_day:
        try:
            frame = call_akshare(
                ak.stock_zh_a_daily,
                symbol=_market_prefix(symbol) + symbol,
                start_date=start.strftime("%Y%m%d"),
                end_date=analysis_date.strftime("%Y%m%d"),
                adjust="qfq",
            )
            previous_close = None
            for row in sorted(_records(frame), key=lambda item: str(item.get("date") or item.get("日期") or "")):
                day = _date(row.get("date") or row.get("日期"))
                close = _number(row.get("close", row.get("收盘")))
                if day is None or day > analysis_date or close is None:
                    continue
                open_price = _number(row.get("open", row.get("开盘")))
                high = _number(row.get("high", row.get("最高")))
                low = _number(row.get("low", row.get("最低")))
                turnover = _number(row.get("turnover", row.get("换手率")))
                if turnover is not None and 0 < turnover <= 1:
                    turnover *= 100
                change = close - previous_close if previous_close else None
                pct_chg = change / previous_close * 100 if previous_close and change is not None else None
                amplitude = (high - low) / previous_close * 100 if previous_close and high is not None and low is not None else None
                history_by_day[day] = {
                    "open": open_price,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": _number(row.get("volume", row.get("成交量"))),
                    "amount": _number(row.get("amount", row.get("成交额"))),
                    "amplitude": round(amplitude, 4) if amplitude is not None else None,
                    "pct_chg": round(pct_chg, 4) if pct_chg is not None else None,
                    "change": round(change, 4) if change is not None else None,
                    "turnover_rate": round(turnover, 4) if turnover is not None else None,
                }
                previous_close = close
        except Exception as exc:
            warnings.append(f"stock_zh_a_daily:{type(exc).__name__}")

    valuations_by_day: dict[date, dict[str, Any]] = {}
    try:
        frame = call_akshare(ak.stock_value_em, symbol=symbol)
        for row in frame.to_dict("records"):
            day = _date(row.get("数据日期"))
            if day is None or day < start or day > analysis_date:
                continue
            valuations_by_day[day] = {
                "pe": _number(row.get("PE(静)")),
                "pe_ttm": _number(row.get("PE(TTM)")),
                "pb": _number(row.get("市净率")),
                "ps_ttm": _number(row.get("市销率")),
                "pcf_ttm": _number(row.get("市现率")),
                "peg": _number(row.get("PEG值")),
                "total_mv": _number(row.get("总市值")),
                "circulating_mv": _number(row.get("流通市值")),
                "total_shares": _number(row.get("总股本")),
                "float_shares": _number(row.get("流通股本")),
            }
    except Exception as exc:
        warnings.append(f"stock_value_em:{type(exc).__name__}")

    documents = []
    for day in sorted(history_by_day):
        quote = history_by_day[day]
        valuation = valuations_by_day.get(day, {})
        item = {
            "symbol": symbol,
            "code": symbol,
            "name": name,
            "market": "CN",
            "period": "daily",
            "data_source": "akshare",
            "source": "akshare",
            "trade_date": day.isoformat(),
            **quote,
            **{key: value for key, value in valuation.items() if value is not None},
            "updated_at": observed_utc,
            "created_at": observed_utc,
        }
        documents.append(item)
    return documents, warnings


def _financial_documents(
    symbol: str, analysis_date: date, observed_utc: datetime, *, financial_years: int = 5,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    warnings = []
    snapshots = []
    periods = []
    rows: list[dict[str, Any]] = []
    columns: list[str] = []
    try:
        frame = call_akshare(ak.stock_financial_abstract, symbol=symbol)
        rows = frame.to_dict("records")
        columns = [
            str(column) for column in frame.columns
            if str(column).isdigit() and len(str(column)) == 8
            and _date(str(column)) is not None and _date(str(column)) <= analysis_date
        ]
        columns.sort(reverse=True)
    except Exception as exc:
        warnings.append(f"stock_financial_abstract:{type(exc).__name__}")

    def metric_value(label: str, period: str) -> float | None:
        for row in rows:
            if str(row.get("指标") or row.get("indicator") or "").strip() == label:
                return _number(row.get(period))
        return None

    if columns:
        latest = columns[0]
        snapshots.append({
            "symbol": symbol,
            "code": symbol,
            "market": "CN",
            "report_period": latest,
            "report_type": "quarterly",
            "data_source": "akshare",
            "source": "akshare",
            "revenue": metric_value("营业总收入", latest),
            "net_income": metric_value("归母净利润", latest),
            "operating_cash_flow": metric_value("经营现金流量净额", latest),
            "roe": metric_value("净资产收益率(ROE)", latest),
            "debt_to_assets": metric_value("资产负债率", latest),
            "raw_data": {"main_indicators": rows},
            "updated_at": observed_utc,
            "created_at": observed_utc,
        })

    raw_sections: dict[str, list[dict[str, Any]]] = {}
    statement_symbol = _market_prefix(symbol).upper() + symbol
    for key, loader in (
        ("income_statement", ak.stock_profit_sheet_by_yearly_em),
        ("balance_sheet", ak.stock_balance_sheet_by_yearly_em),
        ("cashflow_statement", ak.stock_cash_flow_sheet_by_yearly_em),
    ):
        try:
            frame = call_akshare(loader, symbol=statement_symbol)
            selected = [
                row for row in frame.to_dict("records")
                if (_date(row.get("REPORT_DATE")) or date.min) <= analysis_date
            ][:max(1, int(financial_years))]
            if selected:
                raw_sections[key] = selected
        except Exception as exc:
            warnings.append(f"{loader.__name__}:{type(exc).__name__}")
    if raw_sections:
        periods.append({
            "symbol": symbol,
            "code": symbol,
            "market": "CN",
            "report_period": columns[0] if columns else analysis_date.strftime("%Y%m%d"),
            "report_type": "annual",
            "data_source": "akshare",
            "source": "akshare",
            "raw_data": raw_sections,
            "updated_at": observed_utc,
            "created_at": observed_utc,
        })
    return snapshots, periods, warnings


def _news_documents(
    symbol: str, analysis_date: date, observed_utc: datetime, *, window_days: int = 7,
) -> tuple[list[dict[str, Any]], list[str]]:
    warnings = []
    documents = []
    earliest = datetime.combine(analysis_date - timedelta(days=max(1, int(window_days)) - 1), time.min, tzinfo=CN)
    try:
        frame = call_akshare(ak.stock_news_em, symbol=symbol)
        for row in frame.to_dict("records"):
            raw_time = row.get("发布时间")
            if not raw_time:
                continue
            try:
                local = datetime.fromisoformat(str(raw_time).replace("/", "-"))
            except ValueError:
                continue
            if local.tzinfo is None:
                local = local.replace(tzinfo=CN)
            if local.date() > analysis_date or local < earliest:
                continue
            title = str(row.get("新闻标题") or "").strip()
            if not title:
                continue
            documents.append({
                "symbol": symbol,
                "data_source": "akshare",
                "source": "akshare",
                "publish_time": local.astimezone(timezone.utc),
                "title": title,
                "content": str(row.get("新闻内容") or "").strip(),
                "url": str(row.get("新闻链接") or "").strip(),
                "publisher": str(row.get("文章来源") or "").strip(),
                "新闻标题": title,
                "新闻内容": str(row.get("新闻内容") or "").strip(),
                "新闻链接": str(row.get("新闻链接") or "").strip(),
                "文章来源": str(row.get("文章来源") or "").strip(),
                "发布时间": str(raw_time),
                "updated_at": observed_utc,
                "created_at": observed_utc,
            })
    except Exception as exc:
        warnings.append(f"stock_news_em:{type(exc).__name__}")
    return documents, warnings


def bootstrap(
    database,
    *,
    symbol: str,
    analysis_date: date,
    years: int | None = None,
    quote_lookback_days: int | None = None,
    financial_years: int | None = None,
    news_window_days: int | None = None,
    include_news: bool = True,
    include_statements: bool = True,
) -> dict[str, Any]:
    settings = get_settings()
    validate_runtime_settings(settings)
    if not settings.AKSHARE_ENABLED:
        raise RuntimeError("AKShare 数据源已禁用，无法执行数据初始化")
    if quote_lookback_days is None:
        quote_lookback_days = (
            max(1, years) * 366 + 31
            if years is not None
            else settings.DATA_QUOTE_LOOKBACK_DAYS
        )
    if financial_years is None:
        financial_years = settings.DATA_FINANCIAL_YEARS
    if news_window_days is None:
        news_window_days = settings.DATA_NEWS_WINDOW_DAYS
    ensure_indexes(database)
    now_utc = datetime.now(timezone.utc)
    snapshot_local = datetime.combine(analysis_date, time(15), tzinfo=CN)
    observed_utc = min(now_utc, snapshot_local.astimezone(timezone.utc))
    start = analysis_date - timedelta(days=max(1, quote_lookback_days))
    warnings: list[str] = []
    counts = {}

    company, company_warnings = _company_document(symbol, observed_utc)
    warnings.extend(company_warnings)
    counts["stock_basic_info"] = _upsert_many(
        database, "stock_basic_info", [company] if company else [], ("code", "source")
    )

    quotes, quote_warnings = _market_documents(
        symbol, start, analysis_date, observed_utc, (company or {}).get("name")
    )
    warnings.extend(quote_warnings)
    counts["stock_daily_quotes"] = _upsert_many(
        database, "stock_daily_quotes", quotes,
        ("symbol", "market", "period", "data_source", "trade_date"),
    )

    if include_statements:
        snapshots, periods, financial_warnings = _financial_documents(
            symbol, analysis_date, observed_utc, financial_years=financial_years,
        )
        warnings.extend(financial_warnings)
        counts["stock_financial_data"] = _upsert_many(
            database, "stock_financial_data", snapshots, ("symbol", "data_source", "report_period")
        )
        counts["stock_financial_periods"] = _upsert_many(
            database, "stock_financial_periods", periods, ("symbol", "data_source", "report_period")
        )

    if include_news:
        news, news_warnings = _news_documents(
            symbol, analysis_date, observed_utc, window_days=news_window_days,
        )
        warnings.extend(news_warnings)
        counts["stock_news"] = _upsert_many(
            database, "stock_news", news, ("symbol", "data_source", "publish_time", "title")
        )

    from research_engine.persistence.mongo_bindings import MongoToolBindings

    created_binding = MongoToolBindings(database).seed_market_analyst()
    counts["research_tool_bindings"] = 1 if created_binding else 0
    unique_warnings = list(dict.fromkeys(warnings))
    run = {
        "source": "akshare",
        "status": "completed_with_warnings" if unique_warnings else "completed",
        "symbol": symbol,
        "analysis_date": analysis_date.isoformat(),
        "config": {
            "quote_lookback_days": int(quote_lookback_days),
            "financial_years": int(financial_years),
            "news_window_days": int(news_window_days),
            "akshare_timeout_seconds": settings.AKSHARE_TIMEOUT_SECONDS,
            "akshare_max_retries": settings.AKSHARE_MAX_RETRIES,
        },
        "counts": counts,
        "warnings": unique_warnings,
        "started_at": now_utc,
        "finished_at": datetime.now(timezone.utc),
    }
    database["research_data_sync_runs"].insert_one(run)
    return run


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--date", required=True, help="Analysis date, YYYY-MM-DD")
    parser.add_argument("--years", type=int, default=None, help="Deprecated lookback years for quotes and valuation")
    parser.add_argument("--quote-lookback-days", type=int, default=None)
    parser.add_argument("--financial-years", type=int, default=None)
    parser.add_argument("--news-window-days", type=int, default=None)
    parser.add_argument("--skip-news", action="store_true")
    parser.add_argument("--skip-statements", action="store_true")
    parser.add_argument("--export-snapshot", type=Path)
    parser.add_argument("--mongo-uri", default=None)
    parser.add_argument("--database", default=None)
    args = parser.parse_args()
    analysis_date = date.fromisoformat(args.date)
    settings = get_settings()
    validate_runtime_settings(settings)
    if not settings.AKSHARE_ENABLED:
        raise RuntimeError("AKShare 数据源已禁用，无法执行数据初始化")
    mongo_uri = args.mongo_uri or settings.MONGODB_URI
    database_name = args.database or settings.MONGODB_DATABASE
    with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
        database = client[database_name]
        ensure_indexes(database)
        result = bootstrap(
            database,
            symbol=args.symbol,
            analysis_date=analysis_date,
            years=args.years,
            quote_lookback_days=args.quote_lookback_days,
            financial_years=args.financial_years,
            news_window_days=args.news_window_days,
            include_news=not args.skip_news,
            include_statements=not args.skip_statements,
        )
        if args.export_snapshot:
            snapshot = {
                "version": 1,
                "symbol": args.symbol,
                "analysis_date": analysis_date.isoformat(),
                "generated_at": datetime.now(timezone.utc),
                "collections": {},
            }
            for collection in (
                "stock_basic_info", "stock_daily_quotes", "stock_financial_data",
                "stock_financial_periods", "stock_news",
            ):
                query = {"symbol": args.symbol} if collection != "stock_basic_info" else {"code": args.symbol}
                snapshot["collections"][collection] = list(database[collection].find(query, {"_id": 0}))
            args.export_snapshot.parent.mkdir(parents=True, exist_ok=True)
            args.export_snapshot.write_text(json_util.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json_util.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
