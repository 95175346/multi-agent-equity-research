"""Create research model clients from the unified structured model catalog."""

from __future__ import annotations

from pathlib import Path
import os
from typing import Any, Literal

from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI
from pydantic import Field

from ..model_catalog import (
    env_names_for_provider,
    find_api_key,
    load_model_catalog,
    normalize_model_catalog,
)
from ..settings import get_settings

_DEFAULT_API_BASES = {
    "openai": "https://api.openai.com/v1",
    "dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "deepseek": "https://api.deepseek.com/v1",
}
_TOKEN_PARAMS = {"max_tokens", "max_completion_tokens"}


class ResearchChatOpenAI(ChatOpenAI):
    """Generic OpenAI-compatible client with configurable token parameter handling."""

    token_param: Literal["max_tokens", "max_completion_tokens"] = Field(
        default="max_completion_tokens",
        exclude=True,
    )
    preserve_reasoning_content: bool = Field(default=False, exclude=True)

    def _create_chat_result(self, response, generation_info=None):
        result = super()._create_chat_result(response, generation_info)
        if not self.preserve_reasoning_content:
            return result
        raw = response if isinstance(response, dict) else response.model_dump()
        for generation, choice in zip(result.generations, raw.get("choices") or []):
            reasoning = (choice.get("message") or {}).get("reasoning_content")
            if isinstance(generation.message, AIMessage) and isinstance(reasoning, str):
                generation.message.additional_kwargs["reasoning_content"] = reasoning
        return result

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        messages = self._convert_input(input_).to_messages()
        payload = super()._get_request_payload(messages, stop=stop, **kwargs)
        if self.token_param == "max_tokens":
            if "max_completion_tokens" in payload:
                payload["max_tokens"] = payload.pop("max_completion_tokens")
        elif "max_tokens" in payload and "max_completion_tokens" not in payload:
            payload["max_completion_tokens"] = payload.pop("max_tokens")
        if self.preserve_reasoning_content:
            for message, encoded in zip(messages, payload["messages"]):
                if isinstance(message, AIMessage) and "reasoning_content" in message.additional_kwargs:
                    encoded["reasoning_content"] = message.additional_kwargs["reasoning_content"]
        return payload


class ResearchDeepSeekChat(ResearchChatOpenAI):
    """Backward-compatible DeepSeek client preserving reasoning content by default."""

    preserve_reasoning_content: bool = Field(default=True, exclude=True)


def expand_thinking_budget(model):
    """Give thinking models a larger retry budget up to 8,000 tokens."""

    if (
        isinstance(model, ResearchChatOpenAI)
        and (model.extra_body or {}).get("thinking") == {"type": "enabled"}
        and model.max_tokens
        and 0 < model.max_tokens < 8000
    ):
        return model.model_copy(update={"max_tokens": min(8000, model.max_tokens * 2)})
    return model


def describe_model_settings(model: object) -> dict[str, Any]:
    """Return safe model metadata suitable for task records."""

    if not isinstance(model, ChatOpenAI):
        return {}
    pricing_version = None
    metadata = getattr(model, "metadata", None) or {}
    if isinstance(metadata, dict):
        pricing_version = metadata.get("pricing_version")
    return {
        "model": model.model_name,
        "provider": metadata.get("research_provider"),
        "temperature": model.temperature,
        "max_tokens": model.max_tokens,
        "thinking": (model.extra_body or {}).get("thinking"),
        "reasoning_effort": model.reasoning_effort,
        "token_param": getattr(model, "token_param", "max_completion_tokens"),
        "pricing_version": pricing_version,
    }


def get_model_catalog() -> dict[str, Any]:
    path = Path(get_settings().MODEL_CONFIG_PATH)
    return load_model_catalog(path)


def _catalog_view(catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    return normalize_model_catalog(catalog if catalog is not None else get_model_catalog(), validate=False)


def _valid_api_key(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    candidate = value.strip()
    if len(candidate) < 8:
        return False
    lowered = candidate.lower()
    return lowered not in {"change-me", "your-api-key", "placeholder", "sk-xxx"}


def provider_api_key(provider: str, model_config: dict[str, Any] | None = None) -> str | None:
    catalog = _catalog_view()
    provider_id = str(provider or "").strip().lower()
    if not provider_id and isinstance(model_config, dict):
        provider_id = str(model_config.get("provider") or "").strip().lower()
    provider_config = (catalog.get("providers") or {}).get(provider_id, {})
    configured = find_api_key(provider_id, model_config or {}, provider_config)
    if configured:
        return configured
    # Keep a final compatibility path for callers that pass an explicit api_key_env
    # without a matching provider entry in a test catalog.
    for name in env_names_for_provider(provider_id, model_config or {}, provider_config):
        value = os.getenv(name)
        if _valid_api_key(value):
            return value.strip()
    return None


def _select_model_config(model_name: str) -> tuple[str, dict[str, Any]]:
    catalog = _catalog_view()
    models = catalog.get("models") or {}
    requested = model_name.strip()
    if not requested:
        raise ValueError("模型名称不能为空")
    provider_name, separator, configured_name = requested.partition("::")
    if not separator:
        provider_name, configured_name = "", requested
    candidates: list[tuple[str, dict[str, Any]]] = []
    if requested in models:
        candidates.append((requested, dict(models[requested])))
    for key, raw in models.items():
        config = dict(raw)
        if config.get("model_name") == configured_name and (
            not provider_name or str(config.get("provider") or "") == provider_name
        ):
            candidates.append((key, config))
    unique = {key: config for key, config in candidates}
    if len(unique) != 1:
        available = ", ".join(sorted(models))
        raise ValueError(f"需要唯一的模型配置，可用模型：{available}")
    key, config = next(iter(unique.items()))
    config.setdefault("config_name", key)
    return key, config


def create_research_chat_model(model_name: str) -> ChatOpenAI:
    """Create a model client using config/models.json and environment variables."""
    _, model_config = _select_model_config(model_name)
    return _build_chat_model(model_config)


def create_reflection_chat_model(database=None, *, timeout: int = 30) -> ChatOpenAI | None:
    try:
        catalog = _catalog_view()
        model_name = catalog.get("reflection_model") or catalog.get("default_model")
        if not model_name:
            return None
        _, config = _select_model_config(str(model_name))
        return _build_chat_model(config, timeout=timeout)
    except ValueError:
        return None


def get_embedding_config() -> dict[str, Any]:
    catalog = _catalog_view()
    embedding = catalog.get("embedding")
    if not isinstance(embedding, dict) or not embedding.get("provider") or not embedding.get("model_name"):
        raise ValueError("模型配置缺少 embedding 配置")
    if not embedding.get("base_url"):
        provider = (catalog.get("providers") or {}).get(str(embedding.get("provider")), {})
        if provider.get("base_url"):
            embedding = {**embedding, "base_url": provider["base_url"]}
    if not embedding.get("base_url"):
        raise ValueError("Embedding 配置缺少 Base URL")
    return dict(embedding)


def get_embedding_api_key(provider: str) -> str:
    try:
        embedding = get_embedding_config()
    except ValueError:
        embedding = {}
    key = provider_api_key(provider, embedding if str(embedding.get("provider") or "") == provider else None)
    if not key:
        raise ValueError("缺少 Embedding 配置的 API Key")
    return key


def _build_chat_model(model_config: dict[str, Any], *, timeout: int | None = None) -> ChatOpenAI:
    provider = str(model_config.get("provider") or "").strip()
    configured_name = str(model_config.get("model_name") or "").strip()
    if not provider or not configured_name:
        raise ValueError("模型配置缺少 provider 或 model_name")
    api_key = provider_api_key(provider, model_config)
    if not api_key and not bool(model_config.get("requires_api_key", True)):
        api_key = "not-required"
    if not api_key:
        raise ValueError("所选模型缺少可用的 API Key")
    base_url = model_config.get("base_url") or _DEFAULT_API_BASES.get(provider)
    if not base_url:
        raise ValueError("所选模型需要配置 OpenAI 兼容 API 地址")
    if provider == "dashscope" and base_url.rstrip("/").endswith("/api/v1"):
        base_url = base_url.rstrip("/").removesuffix("/api/v1") + "/compatible-mode/v1"

    token_param = str(model_config.get("token_param") or "max_completion_tokens")
    if token_param not in _TOKEN_PARAMS:
        raise ValueError("模型 token_param 仅支持 max_tokens 或 max_completion_tokens")

    provider_type = str(model_config.get("provider_type") or "").strip().lower()
    preserve_reasoning = bool(model_config.get("preserve_reasoning_content", False))
    client_cls = ResearchDeepSeekChat if provider_type == "deepseek" or preserve_reasoning else ResearchChatOpenAI

    extra_body = dict(model_config.get("extra_body") or {})
    thinking = model_config.get("thinking")
    if isinstance(thinking, bool):
        extra_body.setdefault("thinking", {"type": "enabled" if thinking else "disabled"})
    elif isinstance(thinking, dict):
        extra_body.setdefault("thinking", thinking)

    provider_options: dict[str, Any] = {}
    if model_config.get("use_responses_api") is not None:
        provider_options["use_responses_api"] = bool(model_config.get("use_responses_api"))
    if extra_body:
        provider_options["extra_body"] = extra_body
    reasoning_effort = model_config.get("reasoning_effort")
    if isinstance(reasoning_effort, str) and reasoning_effort.strip():
        provider_options["reasoning_effort"] = reasoning_effort.strip()

    pricing = model_config.get("pricing") if isinstance(model_config.get("pricing"), dict) else {}
    metadata = {
        "research_provider": provider,
        "research_config_name": model_config.get("config_name"),
    }
    if pricing.get("pricing_version"):
        metadata["pricing_version"] = pricing.get("pricing_version")

    return client_cls(
        model=configured_name,
        api_key=api_key,
        base_url=base_url,
        temperature=model_config.get("temperature", 0.2),
        max_tokens=model_config.get("max_tokens", 4000),
        timeout=timeout if timeout is not None else model_config.get("timeout", 60),
        max_retries=int(model_config.get("max_retries", 0) or 0),
        metadata=metadata,
        token_param=token_param,
        preserve_reasoning_content=preserve_reasoning,
        **provider_options,
    )


# Backward-compatible internal alias used by older engine modules.
_provider_api_key = provider_api_key
