"""Application settings loaded from environment variables and a .env file."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> parents[2] is the backend/ directory
BACKEND_DIR: Path = Path(__file__).resolve().parents[2]

_ORIGIN = re.compile(r"^https?://[A-Za-z0-9.-]+(:\d{1,5})?$")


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
    # Concurrency of the event worker (Step 43)
    worker_concurrency: int = Field(default=4, ge=1, le=32)  # events processed at the same time
    background_workers: int = Field(default=4, ge=1, le=64)  # alerts and analyses running at the same time
    background_max_pending: int = Field(default=50, ge=1, le=10000)  # waiting jobs; when full the event thread does the job itself
    worker_shutdown_seconds: int = Field(default=30, ge=1, le=300)  # how long a stop waits for running events and jobs
    # Events about the same application and environment within this time join the same open incident.
    incident_window_minutes: int = Field(default=15, ge=1, le=1440)
    # Severity policy: the starting severity of a problem is raised in production, lowered in development and
    # raised when a container restarts many times (see app/incidents/severity.py).
    severity_policy_enabled: bool = True
    # Alerts: kept in the database, written to the log, and sent to a webhook if ALERT_WEBHOOK_URL is set.
    alerts_enabled: bool = True
    alert_min_severity: Literal["critical", "high", "medium", "low"] = "high"
    alert_webhook_url: SecretStr | None = None  # the URL of Slack, Discord or any service is a secret: never logged
    alert_webhook_format: Literal["generic", "slack", "discord"] = "generic"
    alert_webhook_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    # Approvals (Step 40): a request waits this long for a decision; an approval can be used this long (Step 41).
    approval_ttl_minutes: int = Field(default=60, ge=1, le=1440)
    approval_valid_minutes: int = Field(default=30, ge=1, le=240)
    # Audit log in the database (Step 40): every audit record of the API and the worker is also kept in the table audit_log.
    audit_db_enabled: bool = True
    # Controlled executor (Step 41). OFF by default. It has its OWN kubeconfig per cluster, with write rights for
    # ONE thing only (patch Deployments, see k8s/30-opspilot-executor-rbac.yaml). The key is the cluster id of the registry.
    # There is no fallback to the read-only or the default kubeconfig.
    executor_enabled: bool = False
    executor_kubeconfigs: dict[str, str] = Field(default_factory=dict)
    # Only these namespaces may be changed. Empty = every namespace except kube-system, kube-public and kube-node-lease.
    executor_allowed_namespaces: list[str] = Field(default_factory=list)
    # The same Deployment is not restarted again within this time (stops restart loops). 0 switches it off.
    executor_cooldown_seconds: int = Field(default=300, ge=0, le=86400)
    # Verification after a change (Step 42). It only READS the cluster (the read-only reader of the cluster).
    verify_poll_seconds: int = Field(default=5, ge=1, le=60)  # pause between two looks while the rollout runs
    verify_max_wait_seconds: int = Field(default=120, ge=0, le=600)  # a caller can never make the check wait longer
    verify_auto_resolve: bool = True  # a verdict "resolved" also resolves the incident (a written resolution is kept)
    # Automatic root cause analysis (read-only) when the worker opens an incident or finds a new problem in it.
    rca_enabled: bool = True
    rca_since_minutes: int = Field(default=30, ge=1, le=180)  # how far back logs and events are read
    rca_min_interval_seconds: int = Field(default=60, ge=10, le=3600)  # at most one automatic analysis per incident in this time

    # ---- Kubernetes (read-only) ----
    # Path to the kubeconfig of the read-only opspilot-reader account.
    # Empty means the default kubeconfig (avoid that: it usually has admin rights).
    kube_config_path: str | None = None
    kube_context: str | None = None
    kube_api_timeout_seconds: int = Field(default=10, ge=1, le=120)
    # More clusters (Module 4): the NAME used as credentials_ref in the registry -> path of a read-only kubeconfig.
    # In backend/.env as JSON on one line. The registry never stores a path, only the name.
    kube_configs: dict[str, str] = Field(default_factory=dict)
    # A collector that watches one cluster only: pods of applications registered in another cluster are ignored.
    collector_cluster_id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{1,40}$")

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

    # ---- Login and roles (Module 5) ----
    # false: no login (local development and the tests). true: every API call except the probes, the login and the
    # GitHub webhook needs a token. AUTH_JWT_SECRET (32+ characters, random) is then required: put it in .env only.
    auth_enabled: bool = False
    auth_jwt_secret: SecretStr | None = None
    auth_token_minutes: int = Field(default=60, ge=5, le=1440)
    auth_max_failures: int = Field(default=5, ge=3, le=20)  # failed logins of one user name before it is locked
    auth_lockout_seconds: int = Field(default=300, ge=30, le=3600)
    auth_allow_self_approval: bool = False  # false: the person who asked for a change can not approve it (four eyes)
    # The first administrator is created at startup if there is no user yet. Remove both values afterwards.
    auth_bootstrap_admin_username: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9._-]{1,39}$")
    auth_bootstrap_admin_password: SecretStr | None = None

    # ---- Dashboard (Module 5, Step 46) ----
    # Browser pages that may call this API (CORS). Exact origins only: no *, no path, no trailing slash.
    # In backend/.env as JSON on one line: CORS_ALLOWED_ORIGINS=["http://localhost:5173"]. Empty list = CORS switched off.
    cors_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"])
    dashboard_cache_seconds: float = Field(default=2.0, ge=0, le=60)  # one overview is shared by all viewers for this long
    dashboard_stream_poll_seconds: float = Field(default=3.0, ge=0.1, le=60)  # how often a live stream looks for changes
    dashboard_stream_max_seconds: int = Field(default=300, ge=1, le=3600)  # a stream ends after this; the browser reconnects
    dashboard_stream_max_clients: int = Field(default=20, ge=1, le=500)  # live streams open at the same time
    dashboard_heartbeat_seconds: float = Field(default=15.0, ge=0.1, le=120)  # a silent stream sends a keep-alive this often

    # ---- Security findings (Module 5, Step 53) ----
    # Folder with Trivy JSON reports (trivy ... --format json). OpsPilot only READS it. Relative to the folder you start
    # OpsPilot from (git-ignored as backend/data/). scripts/scan-local.ps1 writes its reports there.
    security_reports_dir: str = Field(default="data/trivy", min_length=1, max_length=300)
    security_max_report_mb: int = Field(default=20, ge=1, le=200)  # a bigger file is skipped
    security_max_reports: int = Field(default=30, ge=1, le=200)  # only the newest files are read
    security_max_findings_per_report: int = Field(default=5000, ge=100, le=100000)  # the rest of a report is cut off
    security_cache_seconds: float = Field(default=5.0, ge=0, le=300)  # the folder is looked at again after this time

    @field_validator("cors_allowed_origins")
    @classmethod
    def _check_origins(cls, value: list[str]) -> list[str]:
        """Only exact origins such as http://localhost:5173 are accepted (a wrong value must not open the API to every site)."""
        for origin in value:
            if not _ORIGIN.match(origin):
                raise ValueError("CORS_ALLOWED_ORIGINS needs exact origins like http://localhost:5173 (no *, no path, no trailing slash)")
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _require_secret_for_auth(self) -> Self:
        """Fail fast at startup if login is on without a strong signing secret."""
        if self.auth_enabled:
            secret = self.auth_jwt_secret.get_secret_value() if self.auth_jwt_secret else ""
            if len(secret) < 32:
                raise ValueError("AUTH_JWT_SECRET must have at least 32 characters when AUTH_ENABLED=true")
        return self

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