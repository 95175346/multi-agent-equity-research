"""研究链共用的日期规则和 MongoDB 字符串日期查询范围。"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


SHANGHAI = ZoneInfo("Asia/Shanghai")


def _compact(day: date) -> str:
    return day.isoformat().replace("-", "")


def date_ranges(start: date, end: date) -> tuple[dict[str, str], dict[str, str]]:
    return (
        {"$gte": start.isoformat(), "$lte": end.isoformat(), "$regex": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
        {"$gte": _compact(start), "$lte": _compact(end), "$regex": r"^[0-9]{8}$"},
    )


def stable_quote_cutoff(requested: date, now: datetime) -> date:
    local_now = now.astimezone(SHANGHAI)
    stable_date = local_now.date()
    if local_now.hour < 19:
        stable_date -= timedelta(days=1)
    return min(requested, stable_date)
