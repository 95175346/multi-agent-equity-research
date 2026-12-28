"""大盘综合取数入口：由 Agent 代码调用，不暴露为模型工具。"""

from __future__ import annotations


from datetime import timedelta

from ..data.akshare_runtime import call_akshare
from ..data.dates import date_ranges
from ..data.financial_evidence import number, record_date
from .ak_history import cutoff_day, dated, evidence_section


_INDICES = {"sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指",
            "sh000300": "沪深300", "sh000905": "中证500"}


def _breadth(database, cutoff):
    if database is None:
        return "未提供 AKShare 日线缓存，市场宽度未知"
    collection = database["stock_daily_quotes"]
    base = {"data_source": "akshare", "period": "daily", "market": {"$in": ["CN", None]}}
    days = []
    for window in date_ranges(cutoff - timedelta(days=14), cutoff):
        row = collection.find_one({**base, "trade_date": window}, {"trade_date": 1}, sort=[("trade_date", -1)])
        if row:
            days.append(record_date(row["trade_date"]))
    if not days:
        return None
    day = max(days)
    query = {**base, "trade_date": {"$in": [day.isoformat(), day.strftime("%Y%m%d")]}}
    changes = {}
    for row in collection.find(query, {"symbol": 1, "pct_chg": 1}).sort("updated_at", 1):
        change = number(row.get("pct_chg"))
        if change is not None and row.get("symbol"):
            changes[row["symbol"]] = change
    if changes:
        up = sum(value > 0 for value in changes.values())
        down = sum(value < 0 for value in changes.values())
        return (f"实际数据日期：{day}，AKShare 本地日线样本 {len(changes)} 只，"
                f"上涨家数：{up}，下跌家数：{down}，平盘家数：{len(changes)-up-down}。"
                "覆盖范围仅限已缓存股票，全市场家数未知。")


def fetch_index_environment_report(trade_date: str, *, database=None) -> str:
    import akshare as ak

    cutoff = cutoff_day(trade_date)
    start = cutoff - timedelta(days=110)
    series = {}
    issues = []
    for code, name in _INDICES.items():
        try:
            frame = dated(call_akshare(ak.stock_zh_index_daily, symbol=code), "date", start, cutoff)
            if not frame.empty:
                frame = frame[frame["close"].map(lambda x: (number(x) or 0) > 0)].drop_duplicates("date")
            if not frame.empty:
                series[name] = frame.set_index("date")["close"].astype(float)
            else:
                issues.append(f"{name}：窗内无日线")
        except Exception as exc:
            issues.append(f"{name}：{type(exc).__name__}")

    trends = []
    for name, closes in series.items():
        line = f"{name} 实际数据日期：{closes.index[-1]}，指数收盘：{closes.iloc[-1]:.2f}"
        if len(closes) >= 2:
            line += f"，日涨跌幅：{(closes.iloc[-1] / closes.iloc[-2] - 1) * 100:.2f}%"
        trends.append(line)
    if not trends:
        trends.append("查询失败，未取得有效指数日线" if any("窗内无日线" not in item for item in issues)
                      else "未取得有效指数日线")
    trends.extend(issues)

    def environment():
        reference = series.get("上证指数")
        if reference is None:
            return None
        day = reference.index[-1]
        table = call_akshare(ak.stock_sse_deal_daily, date=day.strftime("%Y%m%d")).set_index("单日情况")
        values = []
        for key, unit in (("平均市盈率", "倍"), ("换手率", "%")):
            value = number(table.at[key, "主板A"])
            if value is not None:
                values.append(f"{key} {value:g}{unit}")
        if values:
            return f"实际数据日期：{day}，上交所主板 A 股，" + "，".join(values)

    def cycle():
        closes = series.get("上证指数")
        if closes is None or len(closes) < 60:
            return "数据不足，计算上证指数均线需要 60 个交易日"
        short = closes.tail(20).mean()
        long = closes.tail(60).mean()
        return (f"实际数据日期：{closes.index[-1]}，上证指数 MA20：{short:.2f}，MA60：{long:.2f}，"
                f"收盘：{closes.iloc[-1]:.2f}。仅作价格趋势参照。")

    return "\n\n".join((f"大盘分析师综合报告\n请求分析日期：{trade_date}，来源：AKShare",
                         "主要指数走势分析\n" + "\n".join(trends),
                         evidence_section("市场宽度分析", lambda: _breadth(database, cutoff)),
                         evidence_section("市场环境评估", environment),
                         evidence_section("市场周期判断", cycle)))


def demo_index_environment_report(trade_date: str) -> str:
    """返回离线演示数据；不连接行情服务，也不模拟模型工具调用。"""

    return "\n\n".join((
        "大盘分析师综合报告",
        f"请求分析日期：{trade_date}",
        "主要指数走势分析\n演示数据：指数日线和均线证据未提供。",
        "市场宽度分析\n演示数据：上涨、下跌家数未提供。",
        "市场环境评估\n演示数据：市场环境快照未提供。",
        "市场周期判断\n演示数据：周期识别数据未提供。",
        "固定样例仅用于验证 Agent 成稿，不代表真实市场数据。",
    ))
