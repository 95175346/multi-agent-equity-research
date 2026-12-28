import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.app.services.config_service import build_config_summary
from research_engine.model_catalog import find_api_key, load_model_catalog
from research_engine.settings import Settings, config_version_for, get_settings, reset_settings_cache

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _clear_connection_env(monkeypatch):
    for name in (
        "MONGODB_URI", "MONGODB_DATABASE", "REDIS_URL", "DASHSCOPE_API_KEY",
        "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "DOTENV_FILE",
    ):
        monkeypatch.delenv(name, raising=False)


def test_reads_dotenv_authenticated_urls_and_api_keys(tmp_path, monkeypatch):
    _clear_connection_env(monkeypatch)
    env_file = tmp_path / "settings.env"
    env_file.write_text(
        "\n".join([
            "MONGODB_URI=mongodb://file-user:file-secret@mongo.internal:27017/dotenv_db?authSource=admin&tls=true",
            "MONGODB_DATABASE=dotenv_db",
            "REDIS_URL=rediss://:redis-secret@redis.internal:6380/3",
            "DASHSCOPE_API_KEY=dotenv-dashscope-secret",
        ]),
        encoding="utf-8",
    )

    settings = Settings(_env_file=str(env_file))

    assert settings.MONGODB_DATABASE == "dotenv_db"
    assert settings.mongo_endpoint_summary() == {
        "configured": True,
        "scheme": "mongodb",
        "hosts": "mongo.internal:27017",
        "database": "dotenv_db",
        "tls": True,
        "auth_source_configured": True,
        "database_in_uri_matches": True,
    }
    assert settings.redis_endpoint_summary() == {
        "configured": True,
        "scheme": "rediss",
        "host": "redis.internal",
        "port": 6380,
        "db": 3,
        "tls": True,
        "auth_configured": True,
    }
    assert find_api_key("dashscope", settings=settings) == "dotenv-dashscope-secret"


def test_process_environment_overrides_dotenv(tmp_path, monkeypatch):
    _clear_connection_env(monkeypatch)
    env_file = tmp_path / "settings.env"
    env_file.write_text(
        "MONGODB_URI=mongodb://localhost:27017\n"
        "MONGODB_DATABASE=dotenv_db\n"
        "REDIS_URL=redis://localhost:6379/0\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MONGODB_DATABASE", "process_db")

    settings = Settings(_env_file=str(env_file))

    assert settings.MONGODB_DATABASE == "process_db"


def test_get_settings_uses_configured_dotenv_file(tmp_path, monkeypatch):
    _clear_connection_env(monkeypatch)
    env_file = tmp_path / "custom.env"
    env_file.write_text(
        "MONGODB_URI=mongodb://localhost:27017\n"
        "MONGODB_DATABASE=custom_db\n"
        "REDIS_URL=redis://localhost:6379/4\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DOTENV_FILE", str(env_file))
    reset_settings_cache()
    try:
        settings = get_settings()
        assert settings.MONGODB_DATABASE == "custom_db"
        assert settings.redis_endpoint_summary()["db"] == 4
    finally:
        reset_settings_cache()


@pytest.mark.parametrize("overrides", [
    {"MONGODB_URI": "mongodb://localhost:27017/other_db", "MONGODB_DATABASE": "multi_agent_research"},
    {"MONGODB_URI": "http://localhost:27017"},
    {"MONGODB_DATABASE": "bad/name"},
    {"REDIS_URL": "http://localhost:6379/0"},
    {"REDIS_URL": "redis://localhost:99999/0"},
    {"REDIS_URL": "redis://localhost:6379/not-a-number"},
])
def test_invalid_connection_configuration_is_rejected(overrides):
    with pytest.raises(ValidationError):
        Settings(**overrides)


def test_config_version_is_stable_secret_free_and_tracks_runtime_identity():
    catalog = load_model_catalog(PROJECT_ROOT / "config" / "models.json")
    first = Settings(
        MONGODB_URI="mongodb://user:first-mongo-secret@mongo-a:27017/multi_agent_research?authSource=admin&tls=true",
        MONGODB_DATABASE="multi_agent_research",
        REDIS_URL="redis://:first-redis-secret@redis-a:6379/0",
        DASHSCOPE_API_KEY="first-api-secret",
        MODEL_CONFIG_PATH=PROJECT_ROOT / "config" / "models.json",
    )
    rotated = Settings(
        MONGODB_URI="mongodb://user:second-mongo-secret@mongo-a:27017/multi_agent_research?authSource=admin&tls=true",
        MONGODB_DATABASE="multi_agent_research",
        REDIS_URL="redis://:second-redis-secret@redis-a:6379/0",
        DASHSCOPE_API_KEY="second-api-secret",
        MODEL_CONFIG_PATH=PROJECT_ROOT / "config" / "models.json",
    )
    other_mongo = first.model_copy(update={"MONGODB_URI": "mongodb://mongo-b:27017"})
    other_redis = first.model_copy(update={"REDIS_URL": "redis://redis-b:6379/0"})
    changed_catalog = json.loads(json.dumps(catalog))
    changed_catalog["models"]["qwen-flash"]["temperature"] = 0.5

    version = config_version_for(first, catalog)
    assert version == config_version_for(rotated, catalog)
    assert version != config_version_for(other_mongo, catalog)
    assert version != config_version_for(other_redis, catalog)
    assert version != config_version_for(first, changed_catalog)

    assert "first-mongo-secret" not in repr(first)
    assert "first-redis-secret" not in repr(first)
    assert "first-api-secret" not in repr(first)
    summary = json.dumps(build_config_summary(first), ensure_ascii=False)
    for secret in ("first-mongo-secret", "first-redis-secret", "first-api-secret"):
        assert secret not in summary
    assert "mongo-a:27017" in summary
    assert "redis-a" in summary


def test_get_settings_validation_errors_do_not_echo_credentials(monkeypatch, tmp_path):
    _clear_connection_env(monkeypatch)
    monkeypatch.setenv("DOTENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("MONGODB_DATABASE", "multi_agent_research")
    monkeypatch.setenv(
        "MONGODB_URI",
        "mongodb://user:super-secret-password@localhost:27017/conflicting_db",
    )
    reset_settings_cache()
    try:
        with pytest.raises(ValueError) as error:
            get_settings()
        assert "super-secret-password" not in str(error.value)
        assert "runtime" in str(error.value) or "MONGODB_URI" in str(error.value)
    finally:
        reset_settings_cache()
