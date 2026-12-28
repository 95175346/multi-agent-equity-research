"""Structured model catalog loading, validation, and availability checks."""

from __future__ import annotations

import json
import os
from pathlib import Path

from dotenv import dotenv_values
from typing import Any, Mapping
from urllib.parse import urlsplit, urlunsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL_CONFIG_PATH = PROJECT_ROOT / "config" / "models.json"

ROLE_NAMES = (
    "analyst",
    "researcher",
    "research_manager",
    "risk_analyst",
    "risk_manager",
    "final_brief",
)
_TOKEN_PARAMS = {"max_tokens", "max_completion_tokens"}
_API_KEY_ALIASES = {
    "dashscope": ["DASHSCOPE_API_KEY", "QWEN_API_KEY"],
    "deepseek": ["DEEPSEEK_API_KEY"],
    "openai": ["OPENAI_API_KEY"],
}


class ModelCatalogError(ValueError):
    """The model catalog is missing required structure or references."""


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _valid_api_key(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    candidate = value.strip()
    if len(candidate) < 8:
        return False
    return candidate.lower() not in {"change-me", "your-api-key", "placeholder", "sk-xxx"}


def _validate_http_url(value: Any, label: str) -> None:
    text = str(value or "").strip()
    if not text:
        raise ModelCatalogError(f"{label} 缺少 URL")
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise ModelCatalogError(f"{label} 的 URL 格式无效") from None
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ModelCatalogError(f"{label} 必须使用 http:// 或 https:// 地址")
    if port is not None and not 1 <= port <= 65535:
        raise ModelCatalogError(f"{label} 的端口必须在 1 到 65535 之间")


def _strip_userinfo(url: Any) -> str | None:
    if not isinstance(url, str) or not url.strip():
        return None
    value = url.strip()
    if "://" not in value:
        return value
    parts = urlsplit(value)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    sensitive = {"api_key", "key", "token", "access_token", "secret", "password"}
    safe_query = "&".join(
        item for item in parts.query.split("&")
        if item and item.split("=", 1)[0].lower() not in sensitive
    )
    return urlunsplit((parts.scheme, host, parts.path, safe_query, ""))


def _non_negative_price(value: Any, label: str) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ModelCatalogError(f"{label} 必须是非负数字或 null")


def _normalize_pricing(model: Mapping[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    raw = config.get("pricing")
    if isinstance(raw, Mapping):
        pricing = dict(raw)
    elif any(key in config for key in ("input_price_per_1k", "output_price_per_1k")):
        pricing = {
            "input_price_per_1k": config.get("input_price_per_1k"),
            "output_price_per_1k": config.get("output_price_per_1k"),
            "currency": config.get("currency", "CNY"),
            "pricing_note": config.get("pricing_note", "configured_estimate_not_supplier_bill"),
        }
    else:
        return None
    pricing.setdefault("currency", "CNY")
    pricing.setdefault("pricing_note", "configured_estimate_not_supplier_bill")
    pricing.setdefault("pricing_version", "not_versioned")
    return pricing


def normalize_model_catalog(
    payload: Mapping[str, Any] | None,
    *,
    validate: bool = True,
) -> dict[str, Any]:
    """Normalize both the versioned schema and legacy inline model configs."""

    if not isinstance(payload, Mapping):
        if validate:
            raise ModelCatalogError("模型目录必须是 JSON 对象")
        return {"default_model": None, "reflection_model": None, "embedding": {}, "providers": {}, "roles": {}, "models": {}}

    raw = json.loads(json.dumps(payload, ensure_ascii=False, default=str))
    version_text = str(raw.get("version") or "1.0")
    try:
        version_major = int(version_text.split(".", 1)[0])
    except ValueError:
        version_major = 1
    structured_catalog = "providers" in raw or version_major >= 2
    providers_raw = _mapping(raw.get("providers"))
    providers: dict[str, dict[str, Any]] = {}
    for provider_id, raw_provider in providers_raw.items():
        if not isinstance(raw_provider, Mapping):
            if validate:
                raise ModelCatalogError(f"供应商 {provider_id} 的配置必须是对象")
            continue
        provider = dict(raw_provider)
        provider["id"] = str(provider_id)
        provider.setdefault("type", "openai_compatible")
        provider.setdefault("requires_api_key", True)
        providers[str(provider_id).strip().lower()] = provider

    models_raw = _mapping(raw.get("models"))
    if validate and not models_raw:
        raise ModelCatalogError("模型目录缺少 models 对象")
    models: dict[str, dict[str, Any]] = {}
    for model_id, raw_model in models_raw.items():
        if not isinstance(raw_model, Mapping):
            if validate:
                raise ModelCatalogError(f"模型 {model_id} 的配置必须是对象")
            continue
        config = dict(raw_model)
        provider_id = str(config.get("provider") or "").strip().lower()
        if provider_id and provider_id not in providers:
            if validate and structured_catalog:
                raise ModelCatalogError(f"模型 {model_id} 引用了未声明的供应商 {provider_id}")
            providers[provider_id] = {
                "id": provider_id,
                "type": "deepseek" if provider_id == "deepseek" else "openai_compatible",
                "requires_api_key": True,
            }
        provider = providers.get(provider_id, {})
        config["id"] = str(model_id)
        config["provider"] = provider_id
        config.setdefault("model_name", str(model_id))
        config.setdefault("enabled", True)
        config.setdefault("capabilities", ["chat"])
        config.setdefault("temperature", 0.2)
        config.setdefault("max_tokens", 4000)
        config.setdefault("token_param", "max_completion_tokens")
        config.setdefault("provider_type", provider.get("type") or "openai_compatible")
        for key in (
            "base_url",
            "timeout",
            "max_retries",
            "api_key_env",
            "use_responses_api",
            "preserve_reasoning_content",
            "extra_body",
            "requires_api_key",
        ):
            if config.get(key) is None and provider.get(key) is not None:
                config[key] = provider[key]
        pricing = _normalize_pricing(raw_model, config)
        if pricing is not None:
            config["pricing"] = pricing
        models[str(model_id)] = config

    embedding = dict(_mapping(raw.get("embedding")))
    if embedding:
        provider_id = str(embedding.get("provider") or "").strip().lower()
        provider = providers.get(provider_id, {})
        embedding.setdefault("provider", provider_id)
        embedding.setdefault("base_url", provider.get("base_url"))
        embedding.setdefault("api_key_env", provider.get("api_key_env"))
        embedding.setdefault("timeout", provider.get("timeout", 20))
        embedding.setdefault("dimensions", 1024)

    default_model = raw.get("default_model")
    if not default_model and models:
        default_model = next((mid for mid, cfg in models.items() if cfg.get("enabled", True)), next(iter(models), None))
    reflection_model = raw.get("reflection_model") or default_model
    roles_raw = _mapping(raw.get("roles"))
    roles: dict[str, str | None] = {}
    for role in ROLE_NAMES:
        value = roles_raw.get(role)
        roles[role] = str(value) if isinstance(value, str) and value.strip() else default_model
    for role, value in roles_raw.items():
        if role not in roles and isinstance(value, str) and value.strip():
            roles[str(role)] = value
    return {
        "version": str(raw.get("version") or "1.0"),
        "default_model": default_model,
        "reflection_model": reflection_model,
        "embedding": embedding,
        "providers": providers,
        "roles": roles,
        "models": models,
    }


def validate_model_catalog(catalog: Mapping[str, Any]) -> dict[str, Any]:
    normalized = normalize_model_catalog(catalog, validate=True)
    models = normalized["models"]
    providers = normalized["providers"]
    default_model = normalized.get("default_model")
    reflection_model = normalized.get("reflection_model")
    if default_model not in models:
        raise ModelCatalogError("default_model 未指向已配置的模型")
    if reflection_model not in models:
        raise ModelCatalogError("reflection_model 未指向已配置的模型")
    for role, model_id in normalized.get("roles", {}).items():
        if model_id not in models:
            raise ModelCatalogError(f"角色 {role} 引用了不存在的模型 {model_id}")

    raw_version = str((catalog.get("version") if isinstance(catalog, Mapping) else None) or "1.0")
    try:
        version_major = int(raw_version.split(".", 1)[0])
    except ValueError:
        version_major = 1
    structured_catalog = (isinstance(catalog, Mapping) and "providers" in catalog) or version_major >= 2
    for provider_id, provider in providers.items():
        if str(provider.get("type") or "").strip() == "":
            raise ModelCatalogError(f"供应商 {provider_id} 缺少 type")
        if structured_catalog and not str(provider.get("base_url") or "").strip():
            raise ModelCatalogError(f"供应商 {provider_id} 缺少 Base URL")
        if str(provider.get("base_url") or "").strip():
            _validate_http_url(provider.get("base_url"), f"供应商 {provider_id} Base URL")
        if structured_catalog and provider.get("requires_api_key", True) and not str(provider.get("api_key_env") or "").strip():
            raise ModelCatalogError(f"供应商 {provider_id} 缺少 API Key 环境变量配置")
        timeout = provider.get("timeout")
        if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
            raise ModelCatalogError(f"供应商 {provider_id} 的 timeout 必须是正数")
        retries = provider.get("max_retries", 0)
        if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
            raise ModelCatalogError(f"供应商 {provider_id} 的 max_retries 必须是非负整数")

    for model_id, config in models.items():
        provider_id = str(config.get("provider") or "")
        if not provider_id or provider_id not in providers:
            raise ModelCatalogError(f"模型 {model_id} 引用了不存在的供应商")
        provider = providers[provider_id]
        if structured_catalog and str(config.get("provider") or "").strip().lower() not in {
            str(key).strip().lower() for key in (catalog.get("providers") or {})
        }:
            raise ModelCatalogError(f"模型 {model_id} 引用了未声明的供应商 {provider_id}")
        if structured_catalog and provider.get("requires_api_key", True) and not str(
            config.get("api_key_env") or provider.get("api_key_env") or ""
        ).strip():
            raise ModelCatalogError(f"模型 {model_id} 的供应商缺少 API Key 环境变量配置")
        if not (config.get("base_url") or provider.get("base_url")):
            raise ModelCatalogError(f"模型 {model_id} 缺少 Base URL")
        _validate_http_url(config.get("base_url") or provider.get("base_url"), f"模型 {model_id} Base URL")
        if not str(config.get("model_name") or "").strip():
            raise ModelCatalogError(f"模型 {model_id} 缺少 model_name")
        token_param = str(config.get("token_param") or "max_completion_tokens")
        if token_param not in _TOKEN_PARAMS:
            raise ModelCatalogError(f"模型 {model_id} 的 token_param 仅支持 max_tokens 或 max_completion_tokens")
        max_tokens = config.get("max_tokens")
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0:
            raise ModelCatalogError(f"模型 {model_id} 的 max_tokens 必须是正整数")
        temperature = config.get("temperature")
        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not 0 <= float(temperature) <= 2:
            raise ModelCatalogError(f"模型 {model_id} 的 temperature 必须在 0 到 2 之间")
        enabled = config.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ModelCatalogError(f"模型 {model_id} 的 enabled 必须是布尔值")
        timeout = config.get("timeout")
        if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
            raise ModelCatalogError(f"模型 {model_id} 的 timeout 必须是正数")
        retries = config.get("max_retries", 0)
        if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
            raise ModelCatalogError(f"模型 {model_id} 的 max_retries 必须是非负整数")
        context_window = config.get("context_window")
        if context_window is not None and (
            isinstance(context_window, bool) or not isinstance(context_window, int) or context_window <= 0
        ):
            raise ModelCatalogError(f"模型 {model_id} 的 context_window 必须是正整数或 null")
        pricing = config.get("pricing")
        if pricing is not None:
            if not isinstance(pricing, Mapping):
                raise ModelCatalogError(f"模型 {model_id} 的 pricing 必须是对象")
            currency = str(pricing.get("currency") or "CNY")
            if len(currency) != 3 or not currency.isalpha() or currency != currency.upper():
                raise ModelCatalogError(f"模型 {model_id} 的价格币种格式无效")
            for key in (
                "input_price_per_1k",
                "output_price_per_1k",
                "cached_input_price_per_1k",
                "reasoning_output_price_per_1k",
            ):
                _non_negative_price(pricing.get(key), f"模型 {model_id} {key}")

    embedding = normalized.get("embedding") or {}
    if embedding:
        provider_id = str(embedding.get("provider") or "")
        provider = providers.get(provider_id, {})
        if not provider_id or provider_id not in providers:
            raise ModelCatalogError("embedding 引用了不存在的供应商")
        if not str(embedding.get("model_name") or "").strip():
            raise ModelCatalogError("embedding 缺少 model_name")
        if not (embedding.get("base_url") or provider.get("base_url")):
            raise ModelCatalogError("embedding 缺少 Base URL")
        _validate_http_url(embedding.get("base_url") or provider.get("base_url"), "embedding Base URL")
        if structured_catalog and provider.get("requires_api_key", True) and not str(
            embedding.get("api_key_env") or provider.get("api_key_env") or ""
        ).strip():
            raise ModelCatalogError("embedding 供应商缺少 API Key 环境变量配置")
        timeout = embedding.get("timeout")
        if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
            raise ModelCatalogError("embedding 的 timeout 必须是正数")
        dimensions = embedding.get("dimensions")
        if isinstance(dimensions, bool) or not isinstance(dimensions, int) or dimensions <= 0:
            raise ModelCatalogError("embedding 的 dimensions 必须是正整数")
    return normalized


def load_model_catalog(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else DEFAULT_MODEL_CONFIG_PATH
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ModelCatalogError("模型目录文件不存在或不可读") from exc
    except ValueError as exc:
        raise ModelCatalogError("模型目录不是有效的 JSON") from exc
    return validate_model_catalog(payload)


def env_names_for_provider(
    provider: str,
    model_config: Mapping[str, Any] | None = None,
    provider_config: Mapping[str, Any] | None = None,
) -> list[str]:
    names: list[str] = []
    for source in (model_config or {}, provider_config or {}):
        explicit = source.get("api_key_env")
        if isinstance(explicit, str) and explicit.strip():
            names.append(explicit.strip())
    if provider:
        names.append(f"{provider.upper()}_API_KEY")
        names.extend(_API_KEY_ALIASES.get(provider, ()))
    return list(dict.fromkeys(names))


def _dotenv_path() -> Path:
    override = os.getenv("DOTENV_FILE")
    return Path(override) if override else PROJECT_ROOT / ".env"


def _settings_api_key(name: str, settings: Any | None = None) -> str | None:
    current = settings
    if current is None:
        try:
            from .settings import get_settings

            current = get_settings()
        except Exception:
            current = None
    if current is None:
        return None
    value = getattr(current, name, None)
    if value is None:
        return None
    if hasattr(value, "get_secret_value"):
        value = value.get_secret_value()
    return value if isinstance(value, str) else None


def find_api_key(
    provider: str,
    model_config: Mapping[str, Any] | None = None,
    provider_config: Mapping[str, Any] | None = None,
    *,
    settings: Any | None = None,
) -> str | None:
    names = env_names_for_provider(provider, model_config, provider_config)
    dotenv: Mapping[str, Any] = {}
    dotenv_loaded = False
    for name in names:
        value = os.getenv(name)
        if _valid_api_key(value):
            return value.strip()
        value = _settings_api_key(name, settings)
        if _valid_api_key(value):
            return value.strip()
        if not dotenv_loaded:
            dotenv = dotenv_values(_dotenv_path())
            dotenv_loaded = True
        value = dotenv.get(name)
        if _valid_api_key(value):
            return str(value).strip()
    return None


def model_availability(
    catalog: Mapping[str, Any],
    model_id: str,
    *,
    demo_mode: bool = False,
    settings: Any | None = None,
) -> tuple[bool, str]:
    normalized = normalize_model_catalog(catalog, validate=False)
    model = (normalized.get("models") or {}).get(str(model_id))
    if not isinstance(model, Mapping):
        return False, "unknown_model"
    if not model.get("enabled", True):
        return False, "disabled"
    if demo_mode:
        return True, "demo_mode"
    provider_id = str(model.get("provider") or "")
    provider = (normalized.get("providers") or {}).get(provider_id, {})
    if not provider.get("requires_api_key", True):
        return True, "ok"
    if find_api_key(provider_id, model, provider, settings=settings):
        return True, "ok"
    return False, "missing_api_key"


def embedding_availability(
    catalog: Mapping[str, Any],
    *,
    demo_mode: bool = False,
    settings: Any | None = None,
) -> tuple[bool, str]:
    normalized = normalize_model_catalog(catalog, validate=False)
    embedding = normalized.get("embedding") or {}
    if not embedding:
        return False, "not_configured"
    if demo_mode:
        return True, "demo_mode"
    provider_id = str(embedding.get("provider") or "")
    provider = (normalized.get("providers") or {}).get(provider_id, {})
    if not provider.get("requires_api_key", True):
        return True, "ok"
    if find_api_key(provider_id, embedding, provider, settings=settings):
        return True, "ok"
    return False, "missing_api_key"


def resolve_role_model(catalog: Mapping[str, Any], role: str) -> str | None:
    normalized = normalize_model_catalog(catalog, validate=False)
    roles = normalized.get("roles") or {}
    value = roles.get(role)
    return str(value) if isinstance(value, str) and value else normalized.get("default_model")


def resolve_role_models(catalog: Mapping[str, Any], *, requested_model: str | None = None) -> dict[str, str]:
    normalized = normalize_model_catalog(catalog, validate=False)
    models = normalized.get("models") or {}
    fallback = requested_model or normalized.get("default_model")
    resolved: dict[str, str] = {}
    for role in ROLE_NAMES:
        model_id = fallback if requested_model else (resolve_role_model(normalized, role) or fallback)
        if model_id in models:
            resolved[role] = str(model_id)
    return resolved


def safe_model_parameters(catalog: Mapping[str, Any], model_id: str) -> dict[str, Any]:
    """Return non-sensitive resolved parameters for task traceability."""

    normalized = normalize_model_catalog(catalog, validate=False)
    config = (normalized.get("models") or {}).get(str(model_id))
    if not isinstance(config, Mapping):
        return {}
    pricing = config.get("pricing") if isinstance(config.get("pricing"), Mapping) else {}
    return {
        "provider": config.get("provider"),
        "model_name": config.get("model_name"),
        "temperature": config.get("temperature"),
        "max_tokens": config.get("max_tokens"),
        "token_param": config.get("token_param"),
        "thinking": config.get("thinking"),
        "reasoning_effort": config.get("reasoning_effort"),
        "timeout": config.get("timeout"),
        "max_retries": config.get("max_retries"),
        "pricing_version": pricing.get("pricing_version"),
    }


def resolved_role_parameters(
    catalog: Mapping[str, Any], resolved_models: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for role, model_id in resolved_models.items():
        parameters = safe_model_parameters(catalog, model_id)
        if parameters:
            result[str(role)] = {"model_id": str(model_id), **parameters}
    return result


def safe_model_list(
    catalog: Mapping[str, Any],
    *,
    demo_mode: bool = False,
    compact: bool = False,
    settings: Any | None = None,
) -> list[dict[str, Any]]:
    normalized = normalize_model_catalog(catalog, validate=False)
    rows: list[dict[str, Any]] = []
    for model_id, config in sorted((normalized.get("models") or {}).items()):
        available, reason = model_availability(normalized, model_id, demo_mode=demo_mode, settings=settings)
        row: dict[str, Any] = {
            "id": model_id,
            "provider": config.get("provider"),
            "model_name": config.get("model_name"),
            "available": available,
            "availability_reason": reason,
        }
        if not compact:
            row.update({
                "enabled": bool(config.get("enabled", True)),
                "capabilities": list(config.get("capabilities") or []),
                "context_window": config.get("context_window"),
                "max_tokens": config.get("max_tokens"),
                "token_param": config.get("token_param"),
                "temperature": config.get("temperature"),
                "thinking": config.get("thinking"),
                "reasoning_effort": config.get("reasoning_effort"),
                "pricing": config.get("pricing"),
            })
        rows.append(row)
    return rows


def safe_catalog_view(
    catalog: Mapping[str, Any],
    *,
    demo_mode: bool = False,
    settings: Any | None = None,
) -> dict[str, Any]:
    normalized = normalize_model_catalog(catalog, validate=False)
    providers = []
    for provider_id, provider in sorted((normalized.get("providers") or {}).items()):
        configured = (
            not bool(provider.get("requires_api_key", True))
            or bool(find_api_key(provider_id, {}, provider, settings=settings))
        )
        providers.append({
            "id": provider_id,
            "type": provider.get("type"),
            "configured": configured,
            "requires_api_key": bool(provider.get("requires_api_key", True)),
        })
    embedding = dict(normalized.get("embedding") or {})
    embedding_available, embedding_reason = embedding_availability(
        normalized, demo_mode=demo_mode, settings=settings,
    )
    if embedding:
        embedding.pop("api_key_env", None)
        embedding["available"] = embedding_available
        embedding["availability_reason"] = embedding_reason
    reflection_id = normalized.get("reflection_model")
    reflection_available, reflection_reason = (
        model_availability(normalized, reflection_id, demo_mode=demo_mode, settings=settings)
        if reflection_id else (False, "not_configured")
    )
    return {
        "version": normalized.get("version"),
        "default_model": normalized.get("default_model"),
        "reflection_model": reflection_id,
        "reflection_available": reflection_available,
        "reflection_availability_reason": reflection_reason,
        "roles": normalized.get("roles") or {},
        "providers": providers,
        "models": safe_model_list(normalized, demo_mode=demo_mode, compact=False, settings=settings),
        "embedding": embedding,
        "base_urls": {
            provider_id: _strip_userinfo(provider.get("base_url"))
            for provider_id, provider in sorted((normalized.get("providers") or {}).items())
        },
    }
