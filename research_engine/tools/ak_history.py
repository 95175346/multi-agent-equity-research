"""AKShare 日频数据的截止日、有限数值和局部失败处理。"""

from datetime import date, datetime

import pandas as pd

from ..data.dates import SHANGHAI, stable_quote_cutoff


def cutoff_day(requested: str) -> date:
    return stable_quote_cutoff(date.fromisoformat(requested), datetime.now(SHANGHAI))


def dated(frame, column, start, stop):
    if frame is None or frame.empty:
        return pd.DataFrame()
    data = frame.copy()
    days = pd.to_datetime(data[column], errors="coerce").dt.normalize()
    data[column] = days.dt.date
    return data[days.between(pd.Timestamp(start), pd.Timestamp(stop))].sort_values(column)


def evidence_section(title, fetch):
    try:
        body = fetch() or "暂无日期范围内的有效记录"
    except Exception as exc:
        body = f"查询失败（{type(exc).__name__}）"
    return f"{title}\n{body}"
