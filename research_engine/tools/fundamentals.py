"""为模型声明并装配样例或 MongoDB 基本面取证工具。"""

from datetime import date

from pymongo.database import Database

from ..data.mongo_fundamentals import read_fundamentals_evidence
from ..examples.fundamentals_sample import DEMO_REQUEST, load_demo_fundamentals_evidence
from ..schemas.fundamentals import FundamentalsEvidence, FundamentalsRequest
from .base import ResearchTool
from .identifiers import FUNDAMENTALS_TOOL_ID


def _load_sample(symbol: str, requested_date: date) -> FundamentalsEvidence:
    if (symbol, requested_date) != (DEMO_REQUEST.symbol, DEMO_REQUEST.requested_date):
        raise ValueError("基本面固定样例仅支持 600519 和 2026-11-29")
    return load_demo_fundamentals_evidence()


def load_demo_fundamentals_tool() -> ResearchTool:
    return ResearchTool(
        tool_id=FUNDAMENTALS_TOOL_ID,
        description="读取指定 A 股和请求日期的基本面固定样例，含公司、财务、现金流、估值及缺失原因。",
        arguments_model=FundamentalsRequest,
        function=_load_sample,
    )


def load_mongo_fundamentals_tool(database: Database) -> ResearchTool:
    def get_evidence(symbol: str, requested_date: date) -> FundamentalsEvidence:
        request = FundamentalsRequest(symbol=symbol, requested_date=requested_date)
        return read_fundamentals_evidence(database, request)

    return ResearchTool(
        tool_id=FUNDAMENTALS_TOOL_ID,
        description="只读查询共享 MongoDB 中本次任务的公司、财务、现金流及估值证据，注明日期和缺失原因。",
        arguments_model=FundamentalsRequest,
        function=get_evidence,
    )
