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

    # ---- Event pipeline ----
    event_backend: Literal["memory", "redis"] = "memory"
    redis_url: str = "redis://localhost:6379/0"
    event_dedup_ttl_seconds: int = Field(default=86400, ge=60)
    event_max_attempts: int = Field(default=3, ge=1, le=10)
    event_retry_base_seconds: float = Field(default=5.0, gt=0)

    # ---- Kubernetes (read-only) ----
    # Path to the kubeconfig of the read-only opspilot-reader account.
    # Empty means the default kubeconfig (avoid that: it usually has admin rights).
    kube_config_path: str | None = None
    kube_context: str | None = None
    kube_api_timeout_seconds: int = Field(default=10, ge=1, le=120)

    # ---- Prometheus (read-only) ----
    # Reach it with: kubectl --context kind-local -n monitoring port-forward svc/prometheus 9090:9090
    prometheus_url: str = "http://127.0.0.1:9090"
    prometheus_timeout_seconds: float = Field(default=10.0, gt=0, le=120)

    # ---- Loki (read-only) ----
    # Reach it with: kubectl --context kind-local -n monitoring port-forward svc/loki 3100:3100
    loki_url: str = "http://127.0.0.1:3100"
    loki_timeout_seconds: float = Field(default=15.0, gt=0, le=120)

    # ---- GitHub REST API (read-only, GitHub Actions status) ----
    # Public repositories work without a token (60 requests per hour).
    # For private repositories use a fine-grained token with only "Actions: Read-only".
    github_token: SecretStr | None = None
    github_api_url: str = "https://api.github.com"
    github_timeout_seconds: float = Field(default=15.0, gt=0, le=120)

    # ---- OpenTelemetry tracing of OpsPilot itself (opt-in) ----
    # Local viewer: docker compose -f docker-compose.observability.yml up -d  (Jaeger UI on http://127.0.0.1:16686)
    otel_enabled: bool = False
    otel_service_name: str = "opspilot-ai"
    otel_exporter_otlp_endpoint: str = "http://127.0.0.1:4318"
    otel_sample_ratio: float = Field(default=1.0, ge=0, le=1)
    otel_export_timeout_seconds: float = Field(default=5.0, gt=0, le=60)

    # ---- RAG (Module 3) ----
    # The first use downloads the model (about 90 MB) from Hugging Face; later runs use the local cache.
    embedding_model: str = Field(default="sentence-transformers/all-MiniLM-L6-v2", pattern=r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)?$")
    embedding_device: str = Field(default="cpu", pattern=r"^(cpu|cuda|mps)$")
    embedding_batch_size: int = Field(default=32, ge=1, le=256)
    # Local ChromaDB folder (relative to the folder you start OpsPilot from; git-ignored as backend/data/).
    vector_store_path: str = Field(default="data/chroma", min_length=1, max_length=300)
    vector_collection: str = Field(default="knowledge", pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{2,62}$")
    rag_chunk_max_chars: int = Field(default=1000, ge=200, le=4000)
    rag_chunk_overlap_chars: int = Field(default=150, ge=0, le=2000)

    # ---- Incident history ----
    # SQLite file now (relative to the folder you start OpsPilot from, git-ignored as backend/data/).
    # Later: postgresql+psycopg://user:password@host/dbname (put the password in .env only).
    database_url: SecretStr = SecretStr("sqlite:///data/opspilot.db")

    # ---- Agent memory ----
    # memory: conversations live in RAM and are lost on restart.
    # sqlite: conversations are saved in a local file (needs: pip install langgraph-checkpoint-sqlite).
    # The file is not encrypted. Operator notes (long-term memory) are stored in DATABASE_URL.
    checkpoint_backend: Literal["memory", "sqlite"] = "memory"
    checkpoint_path: str = Field(default="data/agent_memory.db", min_length=1, max_length=300)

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