"""Uniform API response helpers."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from bson import ObjectId


def _serialize(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "model_dump"):
        return _serialize(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(key): _serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_serialize(item) for item in value]
    return str(value)


def ok(data: Any = None, message: str = "ok") -> dict[str, Any]:
    return {
        "success": True,
        "data": _serialize(data),
        "message": message,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
