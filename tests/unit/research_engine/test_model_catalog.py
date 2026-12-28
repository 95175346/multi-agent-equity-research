from pathlib import Path
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from research_engine.assembly import model_client
from research_engine.assembly.model_client import ResearchChatOpenAI, ResearchDeepSeekChat
from research_engine.model_catalog import (
    ModelCatalogError,
    embedding_availability,
    load_model_catalog,
    model_availability,
    normalize_model_catalog,
    resolve_role_models,
    safe_catalog_view,
    validate_model_catalog,
)
from research_engine.settings import Settings

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MODELS_PATH = PROJECT_ROOT / "config" / "models.json"


def raw_catalog():
    return json.loads(MODELS_PATH.read_text(encoding="utf-8"))


def minimal_structured():
    return {
        "version": "2.0",
        "default_model": "chat",
        "reflection_model": "chat",
        "providers": {
            "vendor": {
                "type": "openai_compatible",
                "base_url": "https://provider.invalid/v1",
                "api_key_env": "VENDOR_API_KEY",
            },
        },
        "embedding": {
            "provider": "vendor",
            "model_name": "embed",
            "dimensions": 8,
        },
        "roles": {
            "analyst": "chat",
            "researcher": "chat",
            "research_manager": "chat",
            "risk_analyst": "chat",
            "risk_manager": "chat",
            "final_brief": "chat",
        },
        "models": {
            "chat": {
                "provider": "vendor",
                "model_name": "chat-model",
                "max_tokens": 1024,
                "temperature": 0.2,
                "pricing": {
                    "currency": "CNY",
                    "input_price_per_1k": 0.01,
                    "output_price_per_1k": 0.02,
                    "pricing_version": "test-v1",
                },
            },
        },
    }


def test_project_catalog_is_structured_and_resolves_roles():
    catalog = load_model_catalog(MODELS_PATH)

    assert catalog["version"] == "2.0"
    assert catalog["default_model"] == "qwen-flash"
    assert set(catalog["providers"]) == {"dashscope", "deepseek"}
    assert catalog["embedding"]["provider"] == "dashscope"
    assert catalog["embedding"]["dimensions"] == 1024
    assert set(catalog["roles"]) >= {
        "analyst", "researcher", "research_manager", "risk_analyst",
        "risk_manager", "final_brief",
    }
    assert set(resolve_role_models(catalog, requested_model="qwen-flash").values()) == {"qwen-flash"}
    assert all(value == "qwen-flash" for value in resolve_role_models(catalog).values())


def test_legacy_catalog_shape_remains_loadable():
    payload = {
        "default_model": "qwen-flash",
        "reflection_model": "qwen-flash",
        "embedding": {
            "provider": "dashscope",
            "model_name": "text-embedding-v4",
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "dimensions": 1024,
        },
        "models": {
            "qwen-flash": {
                "provider": "dashscope",
                "model_name": "qwen-flash",
                "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                "max_tokens": 6000,
                "temperature": 0.2,
            },
        },
    }
    normalized = validate_model_catalog(payload)
    assert normalized["models"]["qwen-flash"]["token_param"] == "max_completion_tokens"
    assert normalized["providers"]["dashscope"]["type"] == "openai_compatible"


@pytest.mark.parametrize("mutate", [
    lambda value: value["models"]["chat"].update({"provider": "missing-provider"}),
    lambda value: value["providers"]["vendor"].pop("base_url"),
    lambda value: value["models"]["chat"]["pricing"].update({"input_price_per_1k": -0.1}),
    lambda value: value["models"]["chat"].update({"token_param": "invalid_token_param"}),
    lambda value: value["models"]["chat"].update({"enabled": "yes"}),
    lambda value: value["embedding"].update({"dimensions": 0}),
    lambda value: value["roles"].update({"analyst": "missing-model"}),
    lambda value: value.update({"reflection_model": "missing-model"}),
])
def test_invalid_structured_catalog_is_rejected(mutate):
    payload = minimal_structured()
    mutate(payload)
    with pytest.raises(ModelCatalogError):
        validate_model_catalog(payload)


def test_availability_uses_selected_settings_and_never_exposes_keys(tmp_path, monkeypatch):
    catalog = load_model_catalog(MODELS_PATH)
    monkeypatch.setattr("research_engine.model_catalog._dotenv_path", lambda: tmp_path / "missing.env")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    settings = Settings(
        MODEL_CONFIG_PATH=MODELS_PATH,
        DASHSCOPE_API_KEY="dashscope-visible-only-to-runtime",
        DEEPSEEK_API_KEY="",
    )

    view = safe_catalog_view(catalog, settings=settings)
    models = {item["id"]: item for item in view["models"]}
    providers = {item["id"]: item for item in view["providers"]}

    assert models["qwen-flash"]["available"] is True
    assert models["deepseek-v4-flash"]["available"] is False
    assert models["deepseek-v4-flash"]["availability_reason"] == "missing_api_key"
    assert providers["dashscope"]["configured"] is True
    assert providers["deepseek"]["configured"] is False
    assert model_availability(catalog, "qwen-flash", settings=settings) == (True, "ok")
    assert embedding_availability(catalog, settings=settings) == (True, "ok")
    rendered = json.dumps(view, ensure_ascii=False)
    assert "dashscope-visible-only-to-runtime" not in rendered
    assert "api_key" not in json.dumps(view["embedding"], ensure_ascii=False).lower()


def test_model_client_behavior_is_driven_by_catalog_fields(monkeypatch):
    catalog = raw_catalog()
    normalized = normalize_model_catalog(catalog)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")
    deepseek = dict(normalized["models"]["deepseek-v4-flash"])
    deepseek["config_name"] = "deepseek-v4-flash"
    client = model_client._build_chat_model(deepseek)

    assert isinstance(client, ResearchDeepSeekChat)
    assert client.preserve_reasoning_content is True
    assert client.token_param == "max_completion_tokens"
    assert client.reasoning_effort == "high"
    assert (client.extra_body or {}).get("thinking") == {"type": "enabled"}
    assert client.max_tokens == 4000

    qwen = dict(normalized["models"]["qwen-flash"])
    qwen["config_name"] = "qwen-flash"
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-dashscope-key")
    chat = model_client._build_chat_model(qwen)
    assert type(chat) is ResearchChatOpenAI
    assert chat.token_param == "max_completion_tokens"


@pytest.mark.parametrize("token_param,expected,removed", [
    ("max_tokens", "max_tokens", "max_completion_tokens"),
    ("max_completion_tokens", "max_completion_tokens", "max_tokens"),
])
def test_token_parameter_name_is_configurable(token_param, expected, removed):
    model = ResearchChatOpenAI(
        model="test-model",
        api_key="test-key",
        base_url="https://example.invalid/v1",
        max_tokens=321,
        token_param=token_param,
    )
    payload = model._get_request_payload([HumanMessage(content="ping")])
    assert payload[expected] == 321
    assert removed not in payload


def test_reasoning_content_is_restored_to_follow_up_messages(monkeypatch):
    normalized = normalize_model_catalog(raw_catalog())
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")
    config = dict(normalized["models"]["deepseek-v4-flash"])
    client = model_client._build_chat_model(config)
    messages = [HumanMessage(content="question"), AIMessage(content="done", additional_kwargs={
        "reasoning_content": "provider reasoning",
    }), HumanMessage(content="next")]
    payload = client._get_request_payload(messages)
    encoded = payload["messages"][1]
    assert encoded["reasoning_content"] == "provider reasoning"

def test_provider_without_api_key_requirement_is_available(tmp_path, monkeypatch):
    payload = minimal_structured()
    payload["providers"]["vendor"]["requires_api_key"] = False
    payload["providers"]["vendor"].pop("api_key_env")
    normalized = validate_model_catalog(payload)
    monkeypatch.setattr("research_engine.model_catalog._dotenv_path", lambda: tmp_path / "missing.env")
    monkeypatch.delenv("VENDOR_API_KEY", raising=False)
    settings = Settings(MODEL_CONFIG_PATH=MODELS_PATH)
    assert model_availability(normalized, "chat", settings=settings) == (True, "ok")
    assert embedding_availability(normalized, settings=settings) == (True, "ok")
    client = model_client._build_chat_model(dict(normalized["models"]["chat"], config_name="chat"))
    assert client.model_name == "chat-model"


def test_custom_provider_key_can_be_resolved_from_dotenv(tmp_path, monkeypatch):
    payload = minimal_structured()
    normalized = validate_model_catalog(payload)
    env_file = tmp_path / "custom.env"
    env_file.write_text("VENDOR_API_KEY=vendor-dotenv-secret\n", encoding="utf-8")
    monkeypatch.setenv("DOTENV_FILE", str(env_file))
    monkeypatch.delenv("VENDOR_API_KEY", raising=False)
    settings = Settings(MODEL_CONFIG_PATH=MODELS_PATH)
    assert model_availability(normalized, "chat", settings=settings) == (True, "ok")
    rendered = json.dumps(safe_catalog_view(normalized, settings=settings), ensure_ascii=False)
    assert "vendor-dotenv-secret" not in rendered
