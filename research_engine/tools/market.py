"""为模型声明并装配样例或 MongoDB 行情工具。"""

import re
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict
from pymongo.database import Database
from pymongo.errors import PyMongoError

from ..data.dates import SHANGHAI, stable_quote_cutoff
from ..data.errors import MarketEvidenceError
from ..data.mongo_market import DEFAULT_LOOKBACK_DAYS, build_quote_evidence, read_market_bars
from ..examples.market_sample import format_demo_market_evidence, load_demo_evidence
from ..schemas.market import MarketEvidence
from .base import ResearchTool
from .identifiers import MARKET_TOOL_ID


class MarketDataToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    start_date: str
    end_date: str


def load_demo_market_tool() -> ResearchTool:
    """创建使用固定样例数据的研究工具。"""

    def get_market_data(ticker: str, start_date: str, end_date: str) -> str:
        if start_date != end_date:
            raise ValueError("演示工具只接受单日请求")
        evidence: MarketEvidence = load_demo_evidence(ticker, end_date)
        return format_demo_market_evidence(evidence)

    return ResearchTool(
        tool_id=MARKET_TOOL_ID,
        description=(
            "读取指定股票和日期的市场行情及技术指标。"
            "演示版本只支持 600519 在 2026-11-29 的固定样例。"
        ),
        arguments_model=MarketDataToolArguments,
        function=get_market_data,
    )


def load_mongo_market_tool(
    database: Database, *, lookback_days: int = DEFAULT_LOOKBACK_DAYS
) -> ResearchTool:
    if not 5 <= lookback_days <= 365:
        raise ValueError("行情回溯范围须在 5 到 365 个自然日之间")

    def get_market_data(ticker: str, start_date: str, end_date: str) -> dict:
        if not re.fullmatch(r"[0-9]{6}", ticker):
            raise MarketEvidenceError("共享行情工具需要六位 A 股股票代码")
        if start_date != end_date:
            raise MarketEvidenceError("请把 start_date 和 end_date 都设为任务分析日期，历史窗口由工具读取")
        try:
            requested = date.fromisoformat(end_date)
        except ValueError:
            raise MarketEvidenceError("工具日期必须使用 YYYY-MM-DD 格式") from None
        if requested.isoformat() != end_date:
            raise MarketEvidenceError("工具日期必须使用 YYYY-MM-DD 格式")
        cutoff = stable_quote_cutoff(requested, datetime.now(SHANGHAI))
        source, rows = read_market_bars(database, ticker, cutoff, lookback_days=lookback_days)
        evidence = build_quote_evidence(
            ticker, requested, cutoff, source, rows, lookback_days=lookback_days
        )
        if not evidence["company_name"]:
            try:
                info = database.stock_basic_info.find_one({"code": ticker}, {"_id": 0, "name": 1})
            except PyMongoError:
                info = None
            evidence["company_name"] = (info or {}).get("name")
        return evidence

    return ResearchTool(
        tool_id=MARKET_TOOL_ID,
        description=(
            "只读查询共享 MongoDB 的 AKShare 日线，发现盘中缓存时从 AKShare 复核整窗并计算技术指标。"
            "ticker 使用任务中的六位股票代码，start_date 和 end_date 都使用任务分析日期。"
            f"在截止日期前回溯 {lookback_days} 个自然日读取全部可用日线，"
            "actual_data_date 为实际最新日线日期。"
        ),
        arguments_model=MarketDataToolArguments,
        function=get_market_data,
    )
