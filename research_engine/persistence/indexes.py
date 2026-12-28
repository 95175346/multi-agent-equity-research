"""Idempotent MongoDB index initialization for runtime collections."""

from __future__ import annotations

from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.errors import PyMongoError

from .reports import ARCHIVES
from .research_tasks import RESEARCH_COLLECTION

ARCHIVE_INDEX_NAME = "owner_created_at_id"
TASK_OWNER_STATUS_INDEX_NAME = "owner_status_created_at"
TASK_EXECUTION_TOKEN_INDEX_NAME = "execution_token"
INDEX_SPECS: dict[str, list[tuple[str, list[tuple[str, int]]]]] = {
    ARCHIVES: [
        (ARCHIVE_INDEX_NAME, [
            ("owner", ASCENDING),
            ("created_at", DESCENDING),
            ("_id", DESCENDING),
        ]),
    ],
    RESEARCH_COLLECTION: [
        (TASK_OWNER_STATUS_INDEX_NAME, [
            ("owner", ASCENDING),
            ("status", ASCENDING),
            ("created_at", DESCENDING),
        ]),
        (TASK_EXECUTION_TOKEN_INDEX_NAME, [("execution_token", ASCENDING)]),
    ],
}


def ensure_indexes(database: Any) -> dict[str, list[str]]:
    """Create all required indexes; repeated calls are safe and idempotent."""

    created: dict[str, list[str]] = {}
    for collection_name, specs in INDEX_SPECS.items():
        collection = database[collection_name]
        for name, keys in specs:
            collection.create_index(keys, name=name)
        created[collection_name] = [name for name, _ in specs]
    return created


def inspect_indexes(database: Any) -> dict[str, Any]:
    """Report whether required indexes are present without changing the database."""

    missing: list[str] = []
    collections: dict[str, list[str]] = {}
    try:
        for collection_name, specs in INDEX_SPECS.items():
            info = database[collection_name].index_information()
            names = sorted(info.keys())
            collections[collection_name] = names
            actual_keys = {
                tuple(tuple(pair) for pair in (entry.get("key") or []))
                for entry in info.values()
                if isinstance(entry, dict)
            }
            for name, keys in specs:
                signature = tuple(tuple(pair) for pair in keys)
                if name not in info and signature not in actual_keys:
                    missing.append(f"{collection_name}.{name}")
    except PyMongoError:
        return {
            "status": "error",
            "collections": collections,
            "missing": missing,
            "error_category": "database_error",
        }
    return {
        "status": "ok" if not missing else "missing",
        "collections": collections,
        "missing": missing,
    }
