"""MongoDB and Redis lifecycle for the standalone backend and worker."""

from __future__ import annotations

from typing import Optional

from pymongo import MongoClient
from pymongo.database import Database
from redis.asyncio import Redis

from .config import get_settings

_mongo_client: Optional[MongoClient] = None
_mongo_db: Optional[Database] = None
_redis: Optional[Redis] = None


def get_mongo_db_sync() -> Database:
    global _mongo_client, _mongo_db
    if _mongo_db is not None:
        return _mongo_db
    settings = get_settings()
    _mongo_client = MongoClient(settings.MONGODB_URI, serverSelectionTimeoutMS=3000, tz_aware=True)
    _mongo_client.admin.command("ping")
    _mongo_db = _mongo_client[settings.MONGODB_DATABASE]
    return _mongo_db


async def init_redis() -> Redis:
    global _redis
    if _redis is None:
        settings = get_settings()
        client = Redis.from_url(settings.REDIS_URL, decode_responses=True)
        await client.ping()
        _redis = client
    return _redis


def get_redis_client() -> Redis:
    if _redis is None:
        raise RuntimeError("Redis 尚未初始化")
    return _redis


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


def close_mongo() -> None:
    global _mongo_client, _mongo_db
    if _mongo_client is not None:
        _mongo_client.close()
    _mongo_client = None
    _mongo_db = None
