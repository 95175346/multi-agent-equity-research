"""个股新闻的 AKShare 直连、缓存读取与可配置时间窗口。"""

from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256

from pymongo.errors import PyMongoError

from ..data.company import company_name
from ..data.akshare_runtime import call_akshare
from ..data.dates import SHANGHAI
from ..settings import get_settings


def load_news_rows(symbol):
    import akshare as ak

    return call_akshare(ak.stock_news_em, symbol=symbol).to_dict("records")


def read_articles(database, ticker, curr_date):
    day = date.fromisoformat(curr_date)
    window_days = max(1, int(getattr(get_settings(), "DATA_NEWS_WINDOW_DAYS", 7)))
    start = datetime.combine(day - timedelta(days=window_days - 1), time.min, SHANGHAI)
    stop = datetime.combine(day + timedelta(days=1), time.min, SHANGHAI)
    batches = []
    errors = []
    if database is not None:
        try:
            rows = database["stock_news"].find({
                "symbol": ticker, "data_source": "akshare", "publish_time": {"$gte": start, "$lt": stop}
            }).sort("publish_time", -1).limit(120)
            batches.append((list(rows), True))
        except PyMongoError as exc:
            errors.append(type(exc).__name__)
    try:
        batches.append((load_news_rows(ticker), False))
    except Exception as exc:
        errors.append(type(exc).__name__)

    name = company_name(database, ticker)
    unique = {}
    for rows, cached in batches:
        for row in rows:
            raw = row.get("发布时间") or row.get("publish_time")
            try:
                stamp = datetime.fromisoformat(str(raw).replace("/", "-"))
            except ValueError:
                continue
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc if cached else SHANGHAI)
            if not start <= stamp < stop:
                continue
            title = " ".join(str(row.get("新闻标题") or row.get("title") or "").split())
            if not title:
                continue
            body = str(row.get("新闻内容") or row.get("content") or row.get("summary") or "").strip()
            relevant = any(term in title for term in (ticker, name))
            mention = relevant or any(term in body for term in (ticker, name))
            if not cached and not mention and name != f"股票{ticker}":
                continue
            article_id = sha256(f"{ticker}|{title}".encode()).hexdigest()[:20]
            article = dict(title=title, body=body, stamp=stamp.astimezone(SHANGHAI),
                           source=row.get("文章来源") or row.get("source") or "AKShare",
                           url=row.get("新闻链接") or row.get("url") or "",
                           priority=2 if relevant else int(mention))
            old = unique.get(article_id)
            if old is None or (article["priority"], len(body)) > (old["priority"], len(old["body"])):
                unique[article_id] = article
    ordered = sorted(unique.items(), key=lambda p: (p[1]["priority"], p[1]["stamp"], p[0]), reverse=True)
    return ordered, errors
