"""Application settings loaded from environment variables and a .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> parents[2] is the backend/ directory
BACKEND_DIR: Path = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed, validated application configuration.

    Values are read from real environment variables first, then from
    backend/.env. Unknown variables in .env are ignored.
    """

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---- Application ----
    app_name: str = "OpsPilot AI"
    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # ---- LLM ----
    llm_provider: Literal["ollama", "gemini"] = "ollama"

    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"
    ollama_timeout_seconds: float = Field(default=120.0, gt=0)

    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.5-flash"

    # ---- Webhooks ----
    github_webhook_secret: SecretStr | None = None

    @model_validator(mode="after")
    def _require_key_for_gemini(self) -> Self:
        """Fail fast at startup if Gemini is selected without an API key."""
        if self.llm_provider == "gemini":
            key = self.gemini_api_key.get_secret_value().strip() if self.gemini_api_key else ""
            if not key:
                raise ValueError("GEMINI_API_KEY must be set when LLM_PROVIDER=gemini")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings (created once per process)."""
    return Settings()
