import json
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pandas as pd
from langchain_core.messages import AIMessage

from research_engine.assembly.live import build_live_market_engine
from research_engine.data.mongo_market import _macd_conclusion, build_quote_evidence
from research_engine.data.dates import stable_quote_cutoff
from research_engine.examples.scripted_model import ScriptedToolCallingModel
from research_engine.tools.identifiers import MARKET_ANALYST_ID, MARKET_TOOL_ID
from research_engine.data.errors import MarketEvidenceError


class MongoMarketTest(unittest.TestCase):
    def test_cutoff_changes_at_19_in_shanghai(self):
        day = date(2026, 11, 27)
        before = datetime(2026, 11, 27, 10, 59, tzinfo=timezone.utc)
        at_cutoff = before + timedelta(minutes=1)
        self.assertEqual(stable_quote_cutoff(day, before), date(2026, 11, 26))
        self.assertEqual(stable_quote_cutoff(day, at_cutoff), day)
        self.assertEqual(stable_quote_cutoff(date(2026, 11, 29), at_cutoff), day)

    def test_evidence_rejects_lookahead(self):
        cutoff = date(2026, 11, 27)
        with self.assertRaisesRegex(MarketEvidenceError, "晚于截止日"):
            build_quote_evidence(
                "600519", cutoff, cutoff, "local", [{"trade_date": "20261130", "close": 1500}]
            )

    def test_evidence_tracks_partial_windows_and_does_not_fill_missing_volume(self):
        end = date(2026, 11, 27)
        rows = [
            {
                "trade_date": (end - timedelta(days=4 - index)).strftime("%Y%m%d"),
                "close": 100 + index,
                "volume": None if index == 2 else 1000,
            }
            for index in range(5)
        ]
        evidence = build_quote_evidence("600519", end, end, "akshare", rows)
        self.assertEqual(evidence["indicators"], {"ma5": 102.0, "ma10": 102.0, "ma20": 102.0, "ma60": 102.0})
        self.assertEqual(evidence["ma_sample_sizes"], {"ma5": 5, "ma10": 5, "ma20": 5, "ma60": 5})
        self.assertEqual(evidence["volume_unit"], "手")
        self.assertIsNone(evidence["volume_5_day_mean"])

    def test_volume_mean_preserves_the_source_unit(self):
        end = date(2026, 11, 27)
        rows = [
            {
                "trade_date": (end - timedelta(days=4 - index)).isoformat(),
                "close": 100 + index,
                "volume": 1000 + index * 10,
            }
            for index in range(5)
        ]
        akshare = build_quote_evidence("600519", end, end, "akshare", rows)
        self.assertEqual((akshare["volume"], akshare["volume_unit"], akshare["volume_5_day_mean"]),
                         (1040, "手", 1020))
        local = build_quote_evidence("600519", end, end, "local", rows)
        self.assertIsNone(local["volume_unit"])
        self.assertIsNone(local["volume_5_day_mean"])

    def test_partial_ma60_uses_all_available_rows_and_marks_sample_size(self):
        end = date(2026, 11, 27)
        closes = [*range(100, 139), 133]
        rows = [
            {
                "trade_date": (end - timedelta(days=39 - index)).isoformat(),
                "close": close,
                "high": close + 1,
                "low": close - 1,
            }
            for index, close in enumerate(closes)
        ]
        rows[-1].update(pre_close=136, pct_chg=99)
        evidence = build_quote_evidence("600519", end, end, "akshare", rows)
        self.assertEqual(evidence["history_days"], 40)
        self.assertEqual(evidence["ma_sample_sizes"]["ma60"], 40)
        self.assertEqual(evidence["indicators"]["ma60"], round(sum(closes) / 40, 4))
        self.assertEqual(evidence["ma_conclusions"]["ma5"], {
            "sample_size": 5,
            "slope_abs": 0.76,
            "slope_pct_per_day": 0.571429,
            "direction": "上行",
            "turning_signal": "拐头向下",
        })
        self.assertEqual(evidence["change_amount"], -5)
        self.assertEqual(evidence["change_percent"], -3.6232)
        self.assertEqual(evidence["recent_5_day_prices"], {
            "sample_size": 5, "high": 139, "low": 132, "mean_close": 135.8,
        })
        self.assertEqual(evidence["rsi_conclusion"], {"arrangement": "空头排列"})
        self.assertEqual(evidence["boll_conclusion"]["region"], "中性区域")
        macd = evidence["macd_conclusion"]
        self.assertEqual(macd["hist_trend"], "柱状图走弱")
        self.assertAlmostEqual(evidence["indicators"]["macd_hist"], macd["dif_dea_difference"] * 2, places=3)

    def test_macd_cross_uses_both_days(self):
        for previous, current, expected in (
            (0, 1, "金叉"),
            (0, -1, "死叉"),
            (-2, -3, "无交叉"),
            (-1, 0, "无交叉"),
        ):
            with self.subTest(previous=previous, current=current):
                result = _macd_conclusion(pd.Series([previous, current]))
                self.assertEqual(result["cross_signal"], expected)
                self.assertEqual(result["previous_histogram"], 2 * previous)

    def test_missing_history_and_zero_boll_width_do_not_invent_conclusions(self):
        end = date(2026, 11, 27)
        short = build_quote_evidence("600519", end, end, "akshare", [
            {"trade_date": end.isoformat(), "close": 100},
        ])
        self.assertEqual(short["ma_conclusions"]["ma5"]["direction"], "样本不足")
        for key in ("change_amount", "macd_conclusion", "rsi_conclusion", "boll_conclusion"):
            self.assertIsNone(short[key])

        flat_rows = [
            {"trade_date": (end - timedelta(days=39 - index)).isoformat(), "close": 100}
            for index in range(40)
        ]
        flat = build_quote_evidence("600519", end, end, "akshare", flat_rows)
        self.assertEqual(flat["boll_conclusion"], {"bandwidth": 0, "position_pct": None, "region": None})
        self.assertEqual(flat["macd_conclusion"]["hist_trend"], "柱状图持平")
        self.assertIsNone(flat["rsi_conclusion"])

    @patch("research_engine.tools.market.stable_quote_cutoff", return_value=date(2026, 11, 29))
    def test_live_workflow_uses_requested_symbol_and_preserves_actual_date(self, _cutoff):
        for symbol, close in [("600519", 1400.0), ("000001", 10.0)]:
            with self.subTest(symbol=symbol):
                database = MagicMock()
                database.stock_basic_info.find_one.return_value = {"name": f"公司 {symbol}"}
                quotes = MagicMock()
                bindings = MagicMock()
                database.__getitem__.side_effect = {
                    "stock_daily_quotes": quotes, "research_tool_bindings": bindings
                }.__getitem__
                bindings.find_one.return_value = {"enabled": True, "tool_ids": [MARKET_TOOL_ID]}
                quotes.find_one.side_effect = [
                    {"trade_date": "2026-11-27", "data_source": "akshare"},
                    {"trade_date": "20261127", "data_source": "akshare"},
                ]
                dashed_cursor, compact_cursor = MagicMock(), MagicMock()
                dashed_cursor.sort.return_value.__enter__.return_value.__iter__.return_value = iter([
                    {"trade_date": "2026-11-27", "close": close, "volume": 100},
                ])
                compact_cursor.sort.return_value.__enter__.return_value.__iter__.return_value = iter([
                    {"trade_date": "20261127", "close": 9999},
                    {"trade_date": "20261126", "close": close - 1},
                ])
                quotes.find.side_effect = [dashed_cursor, compact_cursor]
                request_date = "2026-11-29"
                model = ScriptedToolCallingModel(
                    tool_name=MARKET_TOOL_ID,
                    tool_arguments={"ticker": symbol, "start_date": request_date, "end_date": request_date},
                )
                result = build_live_market_engine(database, model, lookback_days=75).run(
                    {"symbol": symbol, "analysis_date": request_date}
                )
                self.assertEqual(result.status, "completed")
                report = result.reports["market_report"]
                evidence = json.loads(report.split("**行情工具返回**\n\n", 1)[1].split("\n\n", 1)[0])
                self.assertEqual(evidence["requested_date"], request_date)
                self.assertEqual(evidence["actual_data_date"], "2026-11-27")
                self.assertEqual(evidence["query_start_date"], "2026-09-15")
                self.assertEqual(evidence["lookback_days"], 75)
                self.assertEqual(evidence["close"], close)
                self.assertEqual(evidence["company_name"], f"公司 {symbol}")
                self.assertEqual(evidence["history_days"], 2)
                self.assertEqual(
                    [call.args[0]["trade_date"]["$lte"] for call in quotes.find_one.call_args_list],
                    ["2026-11-29", "20261129"],
                )
                self.assertEqual(
                    [call.args[0]["trade_date"]["$lte"] for call in quotes.find.call_args_list],
                    ["2026-11-27", "20261127"],
                )
                self.assertEqual(
                    [call.args[0]["trade_date"]["$gte"] for call in quotes.find.call_args_list],
                    ["2026-09-15", "20260915"],
                )
                self.assertTrue(all(not cursor.limit.called for cursor in (dashed_cursor, compact_cursor)))
                for call in quotes.find.call_args_list:
                    self.assertEqual(call.args[0]["symbol"], symbol)
                    self.assertEqual(call.args[0]["data_source"], "akshare")
                bindings.find_one.assert_called_once_with(
                    {"_id": MARKET_ANALYST_ID}, {"tool_ids": 1, "enabled": 1}
                )
                bindings.update_one.assert_not_called()
                quotes.update_one.assert_not_called()

    def test_empty_quotes_use_tool_budget_and_never_request_final_report(self):
        database = MagicMock()
        bindings = MagicMock()
        bindings.find_one.return_value = {
            "enabled": True, "tool_ids": [MARKET_TOOL_ID],
        }
        quotes = MagicMock()
        quotes.find_one.return_value = None
        database.__getitem__.side_effect = {
            "stock_daily_quotes": quotes, "research_tool_bindings": bindings
        }.__getitem__
        model = MagicMock()
        choose_tool = model.bind_tools.return_value.invoke
        choose_tool.side_effect = [
            AIMessage(content="", tool_calls=[{
                "type": "tool_call",
                "id": f"call-{index}",
                "name": MARKET_TOOL_ID,
                "args": {"ticker": "000001", "start_date": "2026-11-29", "end_date": "2026-11-29"},
            }])
            for index in range(3)
        ]
        engine = build_live_market_engine(database, model)
        result = engine.run({"symbol": "000001", "analysis_date": "2026-11-29"})
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.node_status["market_analyst"], "failed")
        self.assertEqual(result.error_detail["error_stage"], "agent_execution")
        self.assertIn("3 轮", result.error)
        self.assertEqual(choose_tool.call_count, 3)
        model.invoke.assert_not_called()
