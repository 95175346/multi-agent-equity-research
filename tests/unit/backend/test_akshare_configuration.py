from datetime import date, datetime, timedelta, timezone
import time
from unittest.mock import patch

import mongomock
import pandas as pd
import pytest

from research_engine.data import akshare_runtime
from research_engine.settings import Settings
from scripts import bootstrap_akshare


def test_akshare_runtime_respects_enabled_timeout_explicit_timeout_and_retries():
    disabled = Settings(AKSHARE_ENABLED=False)
    with patch.object(akshare_runtime, "get_settings", return_value=disabled):
        with pytest.raises(akshare_runtime.AkShareDisabledError):
            akshare_runtime.call_akshare(lambda: 1)

    timed = Settings(AKSHARE_ENABLED=True, AKSHARE_TIMEOUT_SECONDS=0.02, AKSHARE_MAX_RETRIES=0)
    with patch.object(akshare_runtime, "get_settings", return_value=timed):
        started = time.perf_counter()
        with pytest.raises(TimeoutError):
            akshare_runtime.call_akshare(lambda: time.sleep(0.2))
        assert time.perf_counter() - started < 0.15

    calls = []

    def explicit_timeout(timeout):
        calls.append(timeout)
        return "ok"

    with patch.object(akshare_runtime, "get_settings", return_value=Settings(
        AKSHARE_ENABLED=True, AKSHARE_TIMEOUT_SECONDS=2.5, AKSHARE_MAX_RETRIES=0,
    )):
        assert akshare_runtime.call_akshare(explicit_timeout) == "ok"
    assert calls == [2.5]

    attempts = {"count": 0}

    def flaky():
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise ConnectionError("temporary")
        return "recovered"

    retrying = Settings(
        AKSHARE_ENABLED=True,
        AKSHARE_TIMEOUT_SECONDS=1,
        AKSHARE_MAX_RETRIES=2,
    )
    with patch.object(akshare_runtime, "get_settings", return_value=retrying), \
         patch.object(akshare_runtime.time, "sleep"):
        assert akshare_runtime.call_akshare(flaky) == "recovered"
    assert attempts["count"] == 3


def test_bootstrap_uses_unified_quote_financial_and_news_configuration():
    database = mongomock.MongoClient(tz_aware=True).multi_agent_research
    settings = Settings(
        AKSHARE_ENABLED=True,
        AKSHARE_TIMEOUT_SECONDS=12,
        AKSHARE_MAX_RETRIES=2,
        DATA_QUOTE_LOOKBACK_DAYS=777,
        DATA_FINANCIAL_YEARS=4,
        DATA_NEWS_WINDOW_DAYS=3,
    )
    with patch.object(bootstrap_akshare, "get_settings", return_value=settings), \
         patch.object(bootstrap_akshare, "validate_runtime_settings", return_value={}), \
         patch.object(bootstrap_akshare, "_company_document", return_value=(None, [])), \
         patch.object(bootstrap_akshare, "_market_documents", return_value=([], [])) as market, \
         patch.object(bootstrap_akshare, "_news_documents", return_value=([], [])) as news:
        result = bootstrap_akshare.bootstrap(
            database,
            symbol="600519",
            analysis_date=date(2026, 12, 24),
            include_statements=False,
        )

    assert market.call_args.args[1] == date(2026, 12, 24) - timedelta(days=777)
    assert news.call_args.kwargs["window_days"] == 3
    assert result["config"] == {
        "quote_lookback_days": 777,
        "financial_years": 4,
        "news_window_days": 3,
        "akshare_timeout_seconds": 12,
        "akshare_max_retries": 2,
    }
    stored = database["research_data_sync_runs"].find_one({"symbol": "600519"})
    assert stored["source"] == "akshare"
    assert stored["config"]["quote_lookback_days"] == 777


def test_bootstrap_news_window_filters_old_future_and_invalid_timestamps():
    settings = Settings(DATA_NEWS_WINDOW_DAYS=3)
    frame = pd.DataFrame([
        {"发布时间": "2026-12-22 00:00:00", "新闻标题": "窗口内"},
        {"发布时间": "2026-12-20 23:59:59", "新闻标题": "太旧"},
        {"发布时间": "2026-12-25 00:00:00", "新闻标题": "未来"},
        {"发布时间": "invalid", "新闻标题": "无效"},
        {"发布时间": "2026-12-21 09:00:00", "新闻标题": "窗口首日"},
    ])
    with patch.object(bootstrap_akshare, "get_settings", return_value=settings), \
         patch.object(bootstrap_akshare, "call_akshare", return_value=frame):
        documents, warnings = bootstrap_akshare._news_documents(
            "600519",
            date(2026, 12, 24),
            datetime(2026, 12, 24, tzinfo=timezone.utc),
            window_days=3,
        )

    assert warnings == []
    assert [item["title"] for item in documents] == ["窗口内"]


def test_bootstrap_rejects_disabled_akshare_source():
    database = mongomock.MongoClient().multi_agent_research
    settings = Settings(AKSHARE_ENABLED=False)
    with patch.object(bootstrap_akshare, "get_settings", return_value=settings), \
         patch.object(bootstrap_akshare, "validate_runtime_settings", return_value={}):
        with pytest.raises(RuntimeError, match="AKShare 数据源已禁用"):
            bootstrap_akshare.bootstrap(
                database,
                symbol="600519",
                analysis_date=date(2026, 12, 24),
                include_statements=False,
                include_news=False,
            )
