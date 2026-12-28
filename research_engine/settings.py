"""Unified runtime settings for the standalone research platform."""

from __future__ import annotations

from typing import Literal

from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import unquote, urlsplit

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .model_catalog import load_model_catalog, normalize_model_catalog, validate_model_catalog

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _uri_database(uri: str) -> str:
    parts = urlsplit(str(uri))
    path = unquote(parts.path or "").lstrip("/")
    return path.split("/", 1)[0] if path else ""


def _redis_database(url: str) -> str:
    parts = urlsplit(str(url))
    return (parts.path or "").lstrip("/") or "0"


class Settings(BaseSettings):
    """Single configuration source shared by API, Worker, scripts, and evals."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    APP_NAME: str = "多智能体投研协作平台"
    APP_VERSION: str = "0.1.0"
    FRONTEND_TITLE: str = "智能投研工作台"

    MONGODB_URI: str = Field(default="mongodb://localhost:27017", repr=False)
    MONGODB_DATABASE: str = "multi_agent_research"
    REDIS_URL: str = Field(default="redis://localhost:6379/0", repr=False)

    RESEARCH_API_KEY: str = Field(default="", repr=False)
    PROMPT_BOOTSTRAP_PROFILE: Literal["community"] = "community"
    PROMPT_ADMIN_KEY: str = Field(default="", repr=False)
    DASHSCOPE_API_KEY: str = Field(default="", repr=False)
    DEEPSEEK_API_KEY: str = Field(default="", repr=False)
    OPENAI_API_KEY: str = Field(default="", repr=False)
    CORS_ORIGINS: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:3000,http://127.0.0.1:3000"
    )
    MODEL_CONFIG_PATH: Path = PROJECT_ROOT / "config" / "models.json"

    MARKET_ANALYST_LOOKBACK_DAYS: int = Field(default=60, ge=5, le=365)
    RESEARCH_DEMO_MODE: bool = False

    QUEUE_VISIBILITY_TIMEOUT_SECONDS: int = Field(default=300, ge=1)
    QUEUE_MAX_ATTEMPTS: int = Field(default=3, ge=1)
    QUEUE_POLL_INTERVAL_SECONDS: float = Field(default=1.0, gt=0)
    QUEUE_CLEANUP_INTERVAL_SECONDS: float = Field(default=30.0, gt=0)

    AKSHARE_ENABLED: bool = True
    AKSHARE_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0)
    AKSHARE_MAX_RETRIES: int = Field(default=0, ge=0)
    DATA_FINANCIAL_YEARS: int = Field(default=5, ge=1, le=15)
    DATA_NEWS_WINDOW_DAYS: int = Field(default=7, ge=1, le=30)
    DATA_QUOTE_LOOKBACK_DAYS: int = Field(default=1861, ge=30, le=3650)

    AGENT_EVAL_PRODUCTION_ENABLED: bool = False
    AGENT_EVAL_SAMPLE_RATE: float = Field(default=0.0, ge=0, le=1)
    AGENT_EVAL_DAILY_LIMIT: int = Field(default=0, ge=0)
    EVAL_JUDGE_PROVIDER: str = ""
    EVAL_JUDGE_MODEL: str = ""
    EVAL_JUDGE_API_KEY: str = Field(default="", repr=False)
    EVAL_JUDGE_BASE_URL: str = ""

    @field_validator("MODEL_CONFIG_PATH", mode="after")
    @classmethod
    def resolve_model_config_path(cls, value: Path) -> Path:
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()

    @field_validator("MONGODB_DATABASE")
    @classmethod
    def validate_database_name(cls, value: str) -> str:
        name = str(value or "").strip()
        invalid = set("/\\.\"$*<>:|? ")
        if not name or any(character in invalid for character in name):
            raise ValueError("MONGODB_DATABASE 必须是非空数据库名，且不能包含空白或 /\\.\"$*<>:|? 等非法字符")
        return name

    @model_validator(mode="after")
    def validate_connection_urls(self) -> "Settings":
        try:
            mongo_parts = urlsplit(self.MONGODB_URI)
        except ValueError:
            raise ValueError("MONGODB_URI 格式无效") from None
        mongo_hosts = mongo_parts.netloc.rsplit("@", 1)[-1].strip()
        if mongo_parts.scheme not in {"mongodb", "mongodb+srv"} or not mongo_hosts:
            raise ValueError("MONGODB_URI 必须使用 mongodb:// 或 mongodb+srv:// 连接串并包含主机")
        uri_database = _uri_database(self.MONGODB_URI)
        if uri_database and uri_database != self.MONGODB_DATABASE:
            raise ValueError(
                f"MONGODB_URI 中的数据库名 {uri_database!r} 与 MONGODB_DATABASE "
                f"{self.MONGODB_DATABASE!r} 不一致"
            )

        try:
            redis_parts = urlsplit(self.REDIS_URL)
            redis_port = redis_parts.port
        except ValueError:
            raise ValueError("REDIS_URL 格式或端口无效") from None
        if redis_parts.scheme not in {"redis", "rediss"} or not redis_parts.hostname:
            raise ValueError("REDIS_URL 必须使用 redis:// 或 rediss:// 连接串并包含主机")
        if redis_port is not None and not 1 <= redis_port <= 65535:
            raise ValueError("REDIS_URL 的端口必须在 1 到 65535 之间")
        redis_db = _redis_database(self.REDIS_URL)
        if not redis_db.isdigit():
            raise ValueError("REDIS_URL 的数据库编号必须是非负整数")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [item.strip() for item in self.CORS_ORIGINS.split(",") if item.strip()]

    @property
    def MONGO_URI(self) -> str:
        return self.MONGODB_URI

    @property
    def MONGO_DB(self) -> str:
        return self.MONGODB_DATABASE

    def mongo_endpoint_summary(self) -> dict[str, Any]:
        parts = urlsplit(self.MONGODB_URI)
        query = {
            key.lower(): value
            for part in parts.query.split("&")
            if "=" in part
            for key, value in [part.split("=", 1)]
        }
        hosts = parts.netloc.rsplit("@", 1)[-1]
        tls_values = {str(query.get(key) or "").lower() for key in ("tls", "ssl")}
        return {
            "configured": bool(hosts),
            "scheme": parts.scheme,
            "hosts": hosts,
            "database": self.MONGODB_DATABASE,
            "tls": bool(tls_values & {"true", "1", "yes"}),
            "auth_source_configured": "authsource" in query or bool(parts.username),
            "database_in_uri_matches": not _uri_database(self.MONGODB_URI) or _uri_database(self.MONGODB_URI) == self.MONGODB_DATABASE,
        }

    def redis_endpoint_summary(self) -> dict[str, Any]:
        parts = urlsplit(self.REDIS_URL)
        default_port = 6380 if parts.scheme == "rediss" else 6379
        return {
            "configured": bool(parts.hostname),
            "scheme": parts.scheme,
            "host": parts.hostname,
            "port": parts.port or default_port,
            "db": int(_redis_database(self.REDIS_URL)),
            "tls": parts.scheme == "rediss",
            "auth_configured": bool(parts.username or parts.password),
        }


def _settings_env_file() -> str | None:
    override = os.getenv("DOTENV_FILE")
    return override or str(PROJECT_ROOT / ".env")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    try:
        return Settings(_env_file=_settings_env_file())
    except ValidationError as exc:
        details = []
        for error in exc.errors(include_url=False, include_context=False, include_input=False):
            location = ".".join(str(part) for part in error.get("loc") or ()) or "runtime"
            details.append(f"{location}: {error.get('msg')}")
        raise ValueError("运行时配置无效：" + "；".join(details)) from None


def reset_settings_cache() -> None:
    get_settings.cache_clear()


def validate_runtime_settings(settings: Settings | None = None) -> dict[str, Any]:
    """Validate the model catalog at application or script startup."""

    current = settings or get_settings()
    path = getattr(current, "MODEL_CONFIG_PATH", PROJECT_ROOT / "config" / "models.json")
    return load_model_catalog(path)


def config_version_for(
    settings: Settings | None = None,
    catalog: Mapping[str, Any] | None = None,
) -> str:
    """Return a deterministic, secret-free fingerprint of engine-relevant config."""

    current = settings or get_settings()
    path = getattr(current, "MODEL_CONFIG_PATH", PROJECT_ROOT / "config" / "models.json")
    loaded = catalog if catalog is not None else load_model_catalog(path)
    normalized = validate_model_catalog(loaded)
    mongo_summary = current.mongo_endpoint_summary() if hasattr(current, "mongo_endpoint_summary") else {}
    redis_summary = current.redis_endpoint_summary() if hasattr(current, "redis_endpoint_summary") else {}
    payload = {
        "app_version": str(getattr(current, "APP_VERSION", "0.1.0")),
        "mongodb": {
            "database": str(getattr(current, "MONGODB_DATABASE", "multi_agent_research")),
            "scheme": mongo_summary.get("scheme"),
            "hosts": mongo_summary.get("hosts"),
            "tls": mongo_summary.get("tls", False),
        },
        "redis": {
            "scheme": redis_summary.get("scheme"),
            "host": redis_summary.get("host"),
            "port": redis_summary.get("port"),
            "db": redis_summary.get("db", 0),
            "tls": redis_summary.get("tls", False),
        },
        "queue": {
            "visibility_timeout": int(getattr(current, "QUEUE_VISIBILITY_TIMEOUT_SECONDS", 300)),
            "max_attempts": int(getattr(current, "QUEUE_MAX_ATTEMPTS", 3)),
            "poll_interval": float(getattr(current, "QUEUE_POLL_INTERVAL_SECONDS", 1.0)),
            "cleanup_interval": float(getattr(current, "QUEUE_CLEANUP_INTERVAL_SECONDS", 30.0)),
        },
        "research": {
            "demo_mode": bool(getattr(current, "RESEARCH_DEMO_MODE", False)),
            "lookback_days": int(getattr(current, "MARKET_ANALYST_LOOKBACK_DAYS", 60)),
        },
        "data_source": {
            "akshare_enabled": bool(getattr(current, "AKSHARE_ENABLED", True)),
            "akshare_timeout_seconds": float(getattr(current, "AKSHARE_TIMEOUT_SECONDS", 15.0)),
            "akshare_max_retries": int(getattr(current, "AKSHARE_MAX_RETRIES", 0)),
            "quote_lookback_days": int(getattr(current, "DATA_QUOTE_LOOKBACK_DAYS", 1861)),
            "financial_years": int(getattr(current, "DATA_FINANCIAL_YEARS", 5)),
            "news_window_days": int(getattr(current, "DATA_NEWS_WINDOW_DAYS", 7)),
        },
        "model_catalog": normalized,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def normalized_catalog(catalog: Mapping[str, Any]) -> Mapping[str, Any]:
    """Compatibility helper for callers that pass an already-normalized catalog."""

    return normalize_model_catalog(catalog, validate=False)
