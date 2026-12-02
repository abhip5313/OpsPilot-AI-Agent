"""Unit tests for application settings."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings

ENV_VARS = [
    "APP_NAME",
    "APP_ENV",
    "LOG_LEVEL",
    "LLM_PROVIDER",
    "OLLAMA_BASE_URL",
    "OLLAMA_MODEL",
    "OLLAMA_TIMEOUT_SECONDS",
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove settings-related variables so tests ignore the real machine."""
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def make_settings() -> Settings:
    """Build Settings without reading the developer's real .env file."""
    return Settings(_env_file=None)


def test_defaults_use_local_ollama() -> None:
    settings = make_settings()
    assert settings.llm_provider == "ollama"
    assert settings.ollama_model == "llama3.2:3b"
    assert settings.ollama_base_url == "http://localhost:11434"
    assert settings.app_env == "development"


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:3b")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    settings = make_settings()
    assert settings.ollama_model == "qwen2.5:3b"
    assert settings.log_level == "DEBUG"


def test_gemini_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    with pytest.raises(ValidationError):
        make_settings()


def test_api_key_is_hidden_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-value")
    settings = make_settings()
    assert "super-secret-value" not in repr(settings)
    assert settings.gemini_api_key is not None
    assert settings.gemini_api_key.get_secret_value() == "super-secret-value"


def test_invalid_provider_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "ollma")
    with pytest.raises(ValidationError):
        make_settings()
