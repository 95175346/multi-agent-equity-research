"""按 A 股分析日筛选情绪材料。新闻日期采用上海自然日，MongoDB BSON 时间采用 UTC。"""
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone

from pymongo.errors import PyMongoError

from ..schemas.social import SocialToolResult
from ..settings import get_settings
from .ak_news import load_news_rows as _load_news

CN = timezone(timedelta(hours=8))
POS = ("上涨", "利好", "增长", "突破", "买入", "增持", "大涨", "新高", "预增")
NEG = ("下跌", "利空", "减少", "跌破", "卖出", "减持", "大跌", "新低", "亏损")


def _timestamp(raw):
    # 不为无日期、只有月日或解析失败的消息推断年份。
    try:
        stamp = datetime.fromisoformat(str(raw).strip().replace("/", "-"))
    except ValueError:
        return None
    return stamp.astimezone(CN) if stamp.tzinfo else stamp.replace(tzinfo=CN)


def _rating(delta):
    return "偏多" if delta > 0 else "偏空" if delta < 0 else "中性"


def _uploaded(messages):
    counts = Counter(m.get("sentiment", "neutral") for m in messages)
    delta = (counts["positive"] - counts["negative"]) / len(messages)
    platforms = Counter(str(m.get("platform") or "未知") for m in messages)
    metrics = Counter()
    for m in messages:
        for key, value in (m.get("engagement") or {}).items():
            if key in ("views", "likes", "shares", "comments") and isinstance(value, (float, int)):
                metrics[key] += value
    lines = ["## 社媒情绪分析（用户上传数据）", f"共 {len(messages)} 条消息",
             f"情绪评级：{_rating(delta if abs(delta) > .1 else 0)}，分布 {dict(counts)}",
             f"平台分布 {dict(platforms)}，互动数据 {dict(metrics)}"]
    for m in sorted(messages, key=lambda m: m.get("influence_score") or 0, reverse=True)[:5]:
        stamp = m["publish_time"]
        if not stamp.tzinfo:
            stamp = stamp.replace(tzinfo=timezone.utc)
        lines.append(f"- {stamp.astimezone(CN):%F %T} {str(m.get('content', ''))[:100]}")
    return "\n".join(lines)


def query_sentiment(database, ticker: str, curr_date: str) -> SocialToolResult:
    day = date.fromisoformat(curr_date)
    window_days = max(1, int(getattr(get_settings(), "DATA_NEWS_WINDOW_DAYS", 7)))
    start = datetime.combine(day - timedelta(days=window_days - 1), time.min, CN)
    stop = datetime.combine(day + timedelta(days=1), time.min, CN)
    header = f"{ticker} 情绪分析 · 上海时间 {start:%F} 至 {day.isoformat()}"

    def result(status, text):
        body = header + "\n" + text
        return SocialToolResult(evidence=dict(
            symbol=ticker, requested_date=day, status=status, source="get_stock_sentiment_unified",
            data=body if status == "available" else None,
            reason=None if status == "available" else body,
        ), tool_text=body)

    warning = ""
    try:
        messages = list(database.social_media_messages.find({
            "symbol": ticker, "publish_time": {"$gte": start, "$lt": stop}
        }).sort("publish_time", -1).limit(100)) if database is not None else []
    except PyMongoError:
        warning = "社媒查询失败。"
        messages = []
    if messages:
        return result("available", _uploaded(messages))

    try:
        rows = _load_news(ticker)
    except Exception as exc:
        return result("error", warning + f"AKShare 新闻调用失败（{type(exc).__name__}），无法判断情绪。")
    if rows is None:
        return result("error", warning + "AKShare 未返回有效响应，无法判断情绪。")

    titles = {}
    for row in rows:
        stamp = _timestamp(row.get("发布时间") or row.get("publish_time") or row.get("时间"))
        title = row.get("新闻标题") or row.get("标题") or row.get("title")
        if stamp and start <= stamp < stop and isinstance(title, str) and title.strip():
            title = " ".join(title.split())
            titles[title] = max(stamp, titles.get(title, stamp))
    selected = sorted(titles.items(), key=lambda pair: pair[1], reverse=True)[:10]
    if not selected:
        return result("error" if warning else "missing", warning +
                      f"暂无相关数据。AKShare 返回 {len(rows)} 条，窗内有效标题 0 条。无法判断情绪，不得推断中性。")

    pos = sum(w in title for title, _ in selected for w in POS)
    neg = sum(w in title for title, _ in selected for w in NEG)
    text = [warning + "## 新闻回退情绪摘要（AKShare，非真实社媒）",
            f"原始 {len(rows)} 条，窗内去重后采用 {len(selected)} 条。",
            f"情绪评级：{_rating(pos-neg)}（正向词:{pos}, 负向词:{neg}）",
            "仅能解释标题用词。未经正文或公告核实的标题不可作为已确认事件。"]
    text.extend(f"- {stamp:%F %T} {title}" for title, stamp in selected)
    return result("available", "\n".join(text))
