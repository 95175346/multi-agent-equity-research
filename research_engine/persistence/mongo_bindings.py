"""研究版专用的 MongoDB 工具绑定。"""

from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import PyMongoError

from ..tools.identifiers import MARKET_ANALYST_ID, MARKET_TOOL_ID


_COLLECTION = "research_tool_bindings"


class MongoToolBindings:
    def __init__(self, database: Database) -> None:
        self._collection: Collection = database[_COLLECTION]

    def seed_market_analyst(self) -> bool:
        """首次使用时显式登记默认绑定，保留已有配置。"""
        try:
            result = self._collection.update_one(
                {"_id": MARKET_ANALYST_ID},
                {"$setOnInsert": {"enabled": True, "tool_ids": [MARKET_TOOL_ID]}},
                upsert=True,
            )
        except PyMongoError:
            raise RuntimeError("无法初始化 MongoDB 研究工具绑定") from None
        return result.upserted_id is not None

    def get_tool_ids(self, agent_id: str) -> list[str]:
        try:
            record = self._collection.find_one({"_id": agent_id}, {"tool_ids": 1, "enabled": 1})
        except PyMongoError:
            raise RuntimeError("无法读取 MongoDB 研究工具绑定，请检查数据库连接") from None
        if not record or record.get("enabled") is not True:
            return []
        tool_ids = record.get("tool_ids")
        if not isinstance(tool_ids, list) or any(
            not isinstance(tool_id, str) or not tool_id.strip() for tool_id in tool_ids
        ):
            raise ValueError(f"Agent {agent_id} 的研究工具绑定格式错误")
        if len(tool_ids) != len(set(tool_ids)):
            raise ValueError(f"Agent {agent_id} 有重复的工具绑定")
        return tool_ids
