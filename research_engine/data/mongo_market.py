"""读取共享 A 股日线并为研究版 Agent 构造确定性行情证据。"""

import json
import re
from hashlib import sha256
from datetime import date, datetime, time, timedelta, timezone
from math import isfinite

import numpy as np
import pandas as pd
from pymongo.database import Database
from pymongo.errors import PyMongoError

from .dates import SHANGHAI, date_ranges
from .akshare_runtime import call_akshare
from .errors import MarketEvidenceError


_COLLECTION = "stock_daily_quotes"
_VOLUME_UNITS = {"akshare": "手", "tushare": "股"}
DEFAULT_LOOKBACK_DAYS = 60
_MA_WINDOWS = (5, 10, 20, 60)
_BAR_FIELDS = {
    "_id": 0,
    "trade_date": 1,
    "name": 1,
    "open": 1,
    "high": 1,
    "low": 1,
    "close": 1,
    "volume": 1,
    "amount": 1,
    "updated_at": 1,
    "created_at": 1,
    "pre_close": 1,
    "pct_chg": 1,
}



def _quote_date(value: str) -> date:
    if len(value) == 8:
        value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise MarketEvidenceError("日线日期字段无效") from None


def read_market_bars(
    database: Database, ticker: str, cutoff: date, *, lookback_days: int = DEFAULT_LOOKBACK_DAYS
) -> tuple[str, list[dict]]:
    if not 5 <= lookback_days <= 365:
        raise ValueError("行情回溯范围须在 5 到 365 个自然日之间")
    beginning = date.fromordinal(max(1, cutoff.toordinal() - lookback_days))
    query = {
        "symbol": ticker,
        "period": "daily",
        "market": {"$in": ["CN", None]},
        "data_source": "akshare",
    }
    collection = database[_COLLECTION]
    try:
        candidates = []
        for date_range in date_ranges(beginning, cutoff):
            latest = collection.find_one(
                {**query, "trade_date": date_range},
                {"_id": 0, "trade_date": 1, "data_source": 1},
                sort=[("trade_date", -1), ("data_source", 1)],
            )
            if latest:
                candidates.append((_quote_date(latest["trade_date"]), latest["data_source"]))
        if not candidates:
            raise MarketEvidenceError(
                f"{ticker} 在 {beginning.isoformat()} 至 {cutoff.isoformat()} 内没有可用的本地 AKShare 日线"
            )

        latest_day, source = min(candidates, key=lambda item: (-item[0].toordinal(), item[1]))
        rows_by_day = {}
        for date_range in date_ranges(beginning, latest_day):
            series_query = {**query, "data_source": source, "trade_date": date_range}
            cursor = collection.find(series_query, _BAR_FIELDS).sort("trade_date", -1)
            with cursor as rows_cursor:
                for row in rows_cursor:
                    # 同一天两种格式并存时，优先使用当前写入格式 YYYY-MM-DD。
                    rows_by_day.setdefault(_quote_date(row["trade_date"]), row)
    except PyMongoError:
        raise MarketEvidenceError("MongoDB 行情查询失败，请检查连接和读取权限") from None
    if latest_day not in rows_by_day:
        raise MarketEvidenceError("行情读取期间最新日线记录已变化，请重试取数")
    rows = [rows_by_day[day] for day in sorted(rows_by_day)]
    if source == "akshare" and any(_before_close(row) for row in rows):
        # 整窗重取，避免把不同复权基准拼成一条 K 线序列。不回写共享行情库。
        rows = _closed_history(ticker, beginning, cutoff, latest_day)
    return source, rows


def _before_close(row: dict) -> bool:
    stamp = row.get("updated_at") or row.get("created_at")
    if not isinstance(stamp, datetime):
        return False
    if stamp.tzinfo is None:  # PyMongo 默认以无时区 UTC 返回 BSON 日期
        stamp = stamp.replace(tzinfo=timezone.utc)
    close = datetime.combine(_quote_date(row["trade_date"]), time(15), SHANGHAI)
    return stamp < close


def _closed_history(ticker: str, beginning: date, cutoff: date, latest: date) -> list[dict]:
    try:
        import akshare as ak

        frame = call_akshare(
            ak.stock_zh_a_hist,
            symbol=ticker, period="daily", start_date=beginning.strftime("%Y%m%d"),
            end_date=cutoff.strftime("%Y%m%d"), adjust="qfq",
        )
        rows = [
            dict(trade_date=str(item["日期"])[:10], open=item["开盘"], high=item["最高"],
                 low=item["最低"], close=item["收盘"], volume=item["成交量"],
                 amount=item["成交额"], refreshed=True)
            for item in frame.to_dict("records")
            if str(item["股票代码"]) == ticker
            and beginning <= _quote_date(str(item["日期"])[:10]) <= cutoff
        ]
    except Exception as exc:
        raise MarketEvidenceError("缓存含盘中行情，AKShare 收盘日线复核失败") from exc
    if not rows or _quote_date(rows[-1]["trade_date"]) < latest:
        raise MarketEvidenceError("AKShare 未覆盖待复核的盘中行情日期")
    return rows


def _number(value: object, *, minimum: float | None = None) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not isfinite(number) or (minimum is not None and number < minimum):
        return None
    return number


def _volume_unit(source: str, row: dict) -> str | None:
    # 同为 akshare，历史缓存可能来自以股或手计量的不同接口。
    if source != "akshare" or row.get("refreshed") or "amount" not in row:
        return _VOLUME_UNITS.get(source)
    amount = _number(row.get("amount"), minimum=0)
    volume = _number(row.get("volume"), minimum=0)
    if not amount or not volume:
        return None
    ratio = amount / volume / float(row["close"])
    if 0.5 <= ratio <= 2:
        return "股"
    if 50 <= ratio <= 200:
        return "手"
    return None


def _ma_conclusion(series: pd.Series, latest_close: float) -> dict:
    recent = series.tail(5).to_numpy(dtype=float)
    count = len(recent)
    if count < 2:
        return {
            "sample_size": count,
            "slope_abs": None,
            "slope_pct_per_day": None,
            "direction": "样本不足",
            "turning_signal": "样本不足",
        }

    slope = float(np.polyfit(np.arange(count, dtype=float), recent, 1)[0])
    slope_pct = slope / latest_close * 100
    direction = "上行" if slope_pct > 0.02 else "下行" if slope_pct < -0.02 else "走平"
    turning_signal = "未出现拐头"
    if count >= 3:
        previous_step, current_step = np.diff(recent[-3:])
        if previous_step <= 0 < current_step:
            turning_signal = "拐头向上"
        elif previous_step >= 0 > current_step:
            turning_signal = "拐头向下"
        elif current_step > 0:
            turning_signal = "延续上行"
        elif current_step < 0:
            turning_signal = "延续下行"
        else:
            turning_signal = "短期走平"
    return {
        "sample_size": count,
        "slope_abs": round(slope, 6),
        "slope_pct_per_day": round(slope_pct, 6),
        "direction": direction,
        "turning_signal": turning_signal,
    }


def _macd_conclusion(difference: pd.Series) -> dict:
    previous, current = map(float, difference.iloc[-2:])
    if previous <= 0 < current:
        cross = "金叉"
    elif previous >= 0 > current:
        cross = "死叉"
    else:
        cross = "无交叉"
    relation = "DIF>DEA" if current > 0 else "DIF<DEA" if current < 0 else "DIF=DEA"
    trend = "柱状图走强" if current > previous else "柱状图走弱" if current < previous else "柱状图持平"
    return {
        "cross_signal": cross,
        "dif_dea_relation": relation,
        "dif_dea_difference": round(current, 6),
        "hist_trend": trend,
        "previous_histogram": round(2 * previous, 6),
    }


def _technical_evidence(closes: pd.Series) -> dict:
    count = len(closes)
    current = float(closes.iloc[-1])
    averages = {f"ma{days}": closes.rolling(days, min_periods=1).mean() for days in _MA_WINDOWS}
    values = {key: series.iloc[-1] for key, series in averages.items()}
    ma_conclusions = {key: _ma_conclusion(series, current) for key, series in averages.items()}

    # 沿用原行情工具的 EMA 和双倍柱值口径，保留足够的预热日线。
    macd_conclusion = None
    if count >= 35:
        dif = closes.ewm(span=12, adjust=False).mean() - closes.ewm(span=26, adjust=False).mean()
        dea = dif.ewm(span=9, adjust=False).mean()
        difference = dif - dea
        values.update(macd_dif=dif.iloc[-1], macd_dea=dea.iloc[-1], macd_hist=2 * difference.iloc[-1])
        macd_conclusion = _macd_conclusion(difference)

    change = closes.diff().dropna()
    for days in (6, 12, 24):
        if len(change) >= days:
            gain = change.clip(lower=0).ewm(com=days - 1, adjust=True).mean().iloc[-1]
            loss = (-change.clip(upper=0)).ewm(com=days - 1, adjust=True).mean().iloc[-1]
            if loss > 0:
                values[f"rsi{days}"] = 100 * gain / (gain + loss)

    rsi_conclusion = None
    if all(key in values for key in ("rsi6", "rsi12", "rsi24")):
        fast, medium, slow = (values[key] for key in ("rsi6", "rsi12", "rsi24"))
        if fast > medium > slow:
            arrangement = "多头排列"
        elif fast < medium < slow:
            arrangement = "空头排列"
        else:
            arrangement = "震荡整理"
        rsi_conclusion = {"arrangement": arrangement}

    boll_conclusion = None
    if count >= 20:
        mid = values["ma20"]
        width = 2 * closes.tail(20).std()
        upper, lower = mid + width, mid - width
        values.update(boll_mid=mid, boll_upper=upper, boll_lower=lower)
        bandwidth = upper - lower
        position = None
        region = None
        if bandwidth > 0:
            position = (current - lower) / bandwidth * 100
            region = "接近上轨" if position >= 80 else "接近下轨" if position <= 20 else "中性区域"
        boll_conclusion = {
            "bandwidth": round(float(bandwidth), 4),
            "position_pct": round(float(position), 4) if position is not None else None,
            "region": region,
        }
    return {
        "indicators": {key: round(float(value), 4) for key, value in values.items() if isfinite(value)},
        "ma_conclusions": ma_conclusions,
        "macd_conclusion": macd_conclusion,
        "rsi_conclusion": rsi_conclusion,
        "boll_conclusion": boll_conclusion,
    }


def build_quote_evidence(
    ticker: str,
    requested: date,
    cutoff: date,
    source: str,
    rows: list[dict],
    *,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
) -> dict:
    if not rows:
        raise MarketEvidenceError(f"{ticker} 没有可用的本地日线")
    bars = []
    for row in rows:
        day = _quote_date(row["trade_date"])
        if day > cutoff or (bars and day.isoformat() <= bars[-1]["date"]):
            raise MarketEvidenceError(f"{ticker} 日线存在重复、乱序或晚于截止日的记录")
        close = _number(row.get("close"), minimum=0)
        if not close:
            raise MarketEvidenceError(f"{ticker} {day.isoformat()} 的日线缺少有效收盘价")
        bars.append({
            "date": day.isoformat(),
            "open": _number(row.get("open"), minimum=0),
            "high": _number(row.get("high"), minimum=0),
            "low": _number(row.get("low"), minimum=0),
            "close": close,
            "volume": _number(row.get("volume"), minimum=0),
        })

    current = bars[-1]
    technical = _technical_evidence(pd.Series([bar["close"] for bar in bars]))
    upper = technical["indicators"].get("boll_upper")
    high_reaches_upper = None
    if current["high"] is not None and upper is not None:
        high_reaches_upper = current["high"] >= upper
    prior_close = _number(rows[-1].get("pre_close"), minimum=0)
    open_vs_previous_close = None
    comparison_close = prior_close or (bars[-2]["close"] if len(bars) >= 2 else None)
    if comparison_close is not None and current["open"]:
        difference = round(current["open"] - comparison_close, 4)
        open_vs_previous_close = {
            "previous_close": comparison_close,
            "difference": difference,
            "direction": "高开" if difference > 0 else "低开" if difference < 0 else "平开",
        }
    # 原版以实际日线序列的前一条收盘为基准计算涨跌。
    change_base = bars[-2]["close"] if len(bars) >= 2 else prior_close
    change_amount = None
    change_percent = _number(rows[-1].get("pct_chg"))
    if change_base:
        change = current["close"] - change_base
        change_amount = round(change, 4)
        change_percent = round(change / change_base * 100, 4)
    volume_unit = _volume_unit(source, rows[-1])
    recent_bars = bars[-5:]
    volumes = [bar["volume"] for bar in recent_bars]
    volume_mean = None
    if (volume_unit and len(volumes) == 5 and None not in volumes
            and all(_volume_unit(source, row) == volume_unit for row in rows[-5:])):
        volume_mean = round(sum(volumes) / 5, 2)
    highs = [bar["high"] for bar in recent_bars]
    lows = [bar["low"] for bar in recent_bars]
    recent_prices = {
        "sample_size": len(recent_bars),
        "high": max(highs) if None not in highs else None,
        "low": min(lows) if None not in lows else None,
        "mean_close": round(sum(bar["close"] for bar in recent_bars) / len(recent_bars), 4),
    }
    recent_low = None
    minimum = recent_prices["low"]
    if len(recent_bars) == 5 and minimum is not None:
        recent_low = {
            "price": minimum,
            "dates": [bar["date"] for bar in recent_bars if bar["low"] == minimum],
        }
    return {
        "symbol": ticker,
        "company_name": rows[-1].get("name"),
        "requested_date": requested.isoformat(),
        "query_cutoff_date": cutoff.isoformat(),
        "actual_data_date": current["date"],
        "source": "akshare/stock_zh_a_hist" if rows[-1].get("refreshed") else f"{_COLLECTION}/{source}",
        "price_basis": ("缓存含盘中记录，已整窗重取前复权日线" if rows[-1].get("refreshed")
                        else "沿用同一数据源中存储的价格，复权口径未单独核验"),
        "query_start_date": (cutoff - timedelta(days=lookback_days)).isoformat(),
        "lookback_days": lookback_days,
        "history_start_date": bars[0]["date"],
        "history_days": len(bars),
        "history_sha256": sha256(
            json.dumps(bars, ensure_ascii=False, default=str).encode("utf-8")
        ).hexdigest(),
        "close": current["close"],
        "change_amount": change_amount,
        "change_percent": change_percent,
        "volume": current["volume"],
        "volume_unit": volume_unit,
        "volume_5_day_mean": volume_mean,
        **technical,
        "ma_sample_sizes": {f"ma{days}": min(days, len(bars)) for days in _MA_WINDOWS},
        "latest_high_reaches_boll_upper": high_reaches_upper,
        "open_vs_previous_close": open_vs_previous_close,
        "recent_5_day_low": recent_low,
        "recent_5_day_prices": recent_prices,
        "recent_5_daily_bars": recent_bars,
    }
