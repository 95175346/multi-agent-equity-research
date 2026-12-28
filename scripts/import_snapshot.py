"""Import a frozen stock research snapshot into the independent MongoDB database."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any

from bson import json_util
from pymongo import MongoClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from research_engine.persistence.indexes import ensure_indexes
from research_engine.persistence.mongo_bindings import MongoToolBindings
from research_engine.settings import get_settings, validate_runtime_settings

ALLOWED_COLLECTIONS = (
    "stock_basic_info",
    "stock_daily_quotes",
    "stock_financial_data",
    "stock_financial_periods",
    "stock_news",
)

KEY_FIELDS = {
    "stock_basic_info": ("code", "source"),
    "stock_daily_quotes": ("symbol", "market", "period", "data_source", "trade_date"),
    "stock_financial_data": ("symbol", "data_source", "report_period"),
    "stock_financial_periods": ("symbol", "data_source", "report_period"),
    "stock_news": ("symbol", "data_source", "publish_time", "title"),
}


def load_snapshot(path: Path) -> dict[str, Any]:
    payload = json_util.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("快照文件顶层必须是对象")
    collections = payload.get("collections")
    if not isinstance(collections, dict):
        raise ValueError("快照缺少 collections 对象")
    unknown = sorted(set(collections) - set(ALLOWED_COLLECTIONS))
    if unknown:
        raise ValueError("快照包含未允许的集合：" + ", ".join(unknown))
    return payload


def import_snapshot(database, snapshot: dict[str, Any]) -> dict[str, Any]:
    ensure_indexes(database)
    counts: dict[str, int] = {}
    for collection_name in ALLOWED_COLLECTIONS:
        rows = snapshot.get("collections", {}).get(collection_name) or []
        if not isinstance(rows, list):
            raise ValueError(f"{collection_name} 必须是数组")
        changed = 0
        for raw in rows:
            if not isinstance(raw, dict):
                raise ValueError(f"{collection_name} 包含非对象记录")
            document = {key: value for key, value in raw.items() if key != "_id"}
            document.setdefault("updated_at", datetime.now(timezone.utc))
            query = {field: document.get(field) for field in KEY_FIELDS[collection_name]}
            result = database[collection_name].update_one(query, {"$set": document}, upsert=True)
            changed += int(result.upserted_id is not None or result.modified_count > 0)
        counts[collection_name] = changed
    created_binding = MongoToolBindings(database).seed_market_analyst()
    return {
        "symbol": snapshot.get("symbol"),
        "analysis_date": snapshot.get("analysis_date"),
        "collections": counts,
        "research_tool_bindings": 1 if created_binding else 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True, help="JSON snapshot exported by bootstrap_akshare.py")
    parser.add_argument("--mongo-uri", default=None)
    parser.add_argument("--database", default=None)
    args = parser.parse_args()

    snapshot = load_snapshot(args.snapshot)
    settings = get_settings()
    validate_runtime_settings(settings)
    mongo_uri = args.mongo_uri or settings.MONGODB_URI
    database_name = args.database or settings.MONGODB_DATABASE
    with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
        result = import_snapshot(client[database_name], snapshot)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
