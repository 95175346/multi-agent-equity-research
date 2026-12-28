import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock

from langchain_core.messages import AIMessage, ToolMessage
from pymongo.errors import OperationFailure

from research_engine.data.financial_evidence import financial_sections
from research_engine.tools.identifiers import FUNDAMENTALS_TOOL_ID
from research_engine.examples.fundamentals_sample import DEMO_REQUEST
from research_engine.assembly.demo import build_demo_fundamentals_agent
from research_engine.schemas.fundamentals import FundamentalsEvidence
from research_engine.assembly.live import build_live_fundamentals_agent
from research_engine.data.mongo_fundamentals import read_fundamentals_evidence


def mock_database():
    database = MagicMock()
    collections = {}

    def collection(name):
        return collections.setdefault(name, MagicMock())

    database.__getitem__.side_effect = collection
    return database


def cursor(rows):
    result = MagicMock()
    result.__enter__.return_value = result
    result.sort.return_value = result
    result.__iter__.side_effect = lambda: iter(rows)
    return result


def financial_snapshot():
    return {
        "symbol": "600519", "data_source": "akshare", "report_period": "20260930",
        "updated_at": datetime(2026, 12, 2, tzinfo=timezone.utc),
        "roe": 24.47, "debt_to_assets": 11.901568,
        "raw_data": {"main_indicators": [
            {"指标": "经营现金流量净额", "20260930": 80},
            {"指标": "毛利率", "20260930": 89.58},
        ]},
    }


class MongoFundamentalsTest(unittest.TestCase):
    def test_snapshot_after_historical_request_is_not_used_as_disclosed_data(self):
        snapshot = financial_snapshot()
        self.assertEqual(financial_sections([snapshot], [], date(2026, 11, 29))["snapshot"], (None, None))
        current = financial_sections([snapshot], [], date(2026, 12, 7))
        roe = current["snapshot"][1]["roe"]
        self.assertEqual((roe.value, roe.period_end, roe.published_on, roe.observed_on),
                         (24.47, date(2026, 9, 30), None, date(2026, 12, 2)))
        self.assertEqual(current["snapshot"][1]["operating_cash_flow"].basis, "report_snapshot")
        self.assertEqual(current["cash"], (None, None))

    def test_quarter_and_cash_ratios_use_aligned_published_values(self):
        dates = (("20260630", "20260801"), ("20260930", "20261030"))
        income = [
            {"end_date": end, "ann_date": published, "report_type": "1", "n_income_attr_p": profit, "revenue": revenue}
            for (end, published), profit, revenue in zip(dates, (20, 30), (80, 80))
        ]
        cash = [
            {"end_date": end, "ann_date": published, "report_type": "1",
             "n_cashflow_act": flow, "c_pay_acq_const_fiolta": capex}
            for (end, published), flow, capex in zip(dates, (25, 40), (4, 10))
        ]
        income.append({**income[-1], "f_ann_date": "20261130", "n_income_attr_p": 90})
        income.append({**income[1], "ann_date": "20261101", "report_type": "2", "n_income_attr_p": 10})
        income.append({"end_date": "20251231", "ann_date": "20260405", "report_type": "1", "revenue": 70})
        snapshot = {"data_source": "tushare", "raw_data": {
            "income_statement": income, "cashflow_statement": cash,
        }}
        groups = financial_sections([snapshot], [], date(2026, 11, 29))
        statements = groups["statement"][1]
        self.assertEqual([entry.value for entry in statements["revenue_single_quarter"]], [0])
        self.assertEqual(statements["net_profit_attributable_single_quarter"][0].value, 10)
        cash_data = groups["cash"][1]
        self.assertEqual(cash_data["operating_cash_flow_to_net_profit_single_quarter"][0].value, 1.5)
        self.assertEqual(cash_data["free_cash_flow_single_quarter"][0].value, 9)
        self.assertEqual(cash_data["free_cash_flow"][0].published_on, date(2026, 10, 30))

    def test_dated_valuation_and_peer_samples_respect_cutoff_source_and_date(self):
        database = mock_database()
        basics = database["stock_basic_info"]
        basics.find.side_effect = [
            cursor([{"name": "贵州茅台", "industry": "白酒", "industry_source": "system_industry_mapping",
                     "source": "akshare", "pe": 999}]),
            cursor([{"code": "000858"}, {"code": "000568"}]),
        ]
        days = [date(2026, 11, 27) - timedelta(days=index) for index in range(60)]
        rows = [{"data_source": "akshare", "trade_date": day.isoformat(), "pe_ttm": 65 - index}
                for index, day in enumerate(days)]
        rows[1]["pb"] = 6
        rows.insert(0, {"data_source": "tushare", "trade_date": days[0].isoformat(), "pe_ttm": 998})
        rows.append({"data_source": "akshare", "trade_date": "20261129", "pe_ttm": 999, "pb": 999})
        daily = database["stock_daily_quotes"]
        daily.find.side_effect = [
            cursor(rows), cursor([{"data_source": "akshare", "trade_date": "20261127", "pe_ttm": 90}]),
            cursor([
                {"symbol": "000858", "trade_date": "2026-11-27", "pe_ttm": 20},
                {"symbol": "000568", "trade_date": "20261127", "pe_ttm": 30, "pb": 999},
                {"symbol": "000568", "trade_date": "2026-11-26", "pb": 8},
            ]),
        ]
        report = read_fundamentals_evidence(
            database, DEMO_REQUEST, now=datetime(2026, 11, 29, 10, 59, tzinfo=timezone.utc),
        )
        self.assertEqual(report.valuation_cutoff_date, date(2026, 11, 28))
        self.assertEqual(report.valuation_snapshot.data["pe_ttm"].value, 65)
        self.assertEqual(report.valuation_snapshot.data["pb"].actual_data_date, date(2026, 11, 26))
        pe = report.historical_valuation.data["pe_ttm"]
        self.assertEqual((pe.value, pe.sample_count), (100, 60))
        self.assertNotIn("pb", report.historical_valuation.data)
        self.assertEqual(report.peer_comparison.data.industry_medians["pe_ttm"].value, 25)
        self.assertEqual(report.peer_comparison.data.industry_medians["pb"].value, 8)
        self.assertEqual(daily.find.call_args.args[0]["data_source"], "akshare")
        self.assertEqual(basics.find.call_args.args[0]["industry_source"], "system_industry_mapping")

    def test_valuation_falls_back_to_dated_akshare_series(self):
        from unittest.mock import patch
        import pandas as pd

        database = mock_database()
        frame = pd.DataFrame([{"数据日期": "2026-11-27", "PE(TTM)": 23},
                              {"数据日期": "2026-11-30", "PE(TTM)": 999}])
        with patch("akshare.stock_value_em", return_value=frame) as provider:
            report = read_fundamentals_evidence(
                database, DEMO_REQUEST, now=datetime(2026, 11, 29, tzinfo=timezone.utc))
        provider.assert_called_once_with(symbol="600519")
        self.assertEqual(report.valuation_snapshot.source, "akshare/stock_value_em")
        metric = report.valuation_snapshot.data["pe_ttm"]
        self.assertEqual((metric.value, metric.actual_data_date), (23, date(2026, 11, 27)))

    def test_database_failure_is_reported_to_the_model_with_other_available_evidence(self):
        database = mock_database()
        database["stock_basic_info"].find.return_value = cursor([{"name": "贵州茅台", "industry": "白酒"}])
        database["stock_financial_data"].find.side_effect = OperationFailure("server details")
        database["stock_daily_quotes"].find.side_effect = OperationFailure("server details")
        model = MagicMock()
        model.bind_tools.return_value.invoke.return_value = AIMessage(content="", tool_calls=[{
            "name": FUNDAMENTALS_TOOL_ID, "id": "live-1", "args": DEMO_REQUEST.model_dump(mode="json"),
        }])
        draft = build_demo_fundamentals_agent()(DEMO_REQUEST).fundamentals_report
        model.invoke.return_value = AIMessage(content=draft, response_metadata={"finish_reason": "stop"})

        result = build_live_fundamentals_agent(database, model)(DEMO_REQUEST)
        message = model.invoke.call_args.args[0][-2]
        self.assertIsInstance(message, ToolMessage)
        self.assertEqual(message.tool_call_id, "live-1")
        self.assertEqual(FundamentalsEvidence.model_validate_json(message.content), result.evidence)
        self.assertEqual(result.evidence.financial_snapshot.status, "error")
        self.assertEqual(result.evidence.valuation_snapshot.status, "error")
        self.assertEqual(result.evidence.peer_comparison.status, "not_attempted")
        self.assertNotIn("server details", message.content)
