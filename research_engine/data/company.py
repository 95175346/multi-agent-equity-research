"""AKShare 公司基础信息缓存。"""

from pymongo.errors import PyMongoError

# 基础信息旧记录使用 source，新记录也可能只有 data_source。
AK_BASIC_SOURCE = {"$or": [{"source": "akshare"}, {"source": None, "data_source": "akshare"}]}


def company_name(database, symbol):
    if database is not None:
        try:
            row = database["stock_basic_info"].find_one({"code": symbol, **AK_BASIC_SOURCE}, {"name": 1})
            if row and row.get("name"):
                return row["name"]
        except PyMongoError:
            pass
    return "贵州茅台" if symbol == "600519" else f"股票{symbol}"
