"""Response models for health endpoints."""

from pydantic import BaseModel

from app.llm.health import OllamaStatus


class HealthResponse(BaseModel):
    """Liveness response: the process is running."""

    status: str
    app: str
    environment: str


class ReadinessResponse(BaseModel):
    """Readiness response: the app can actually serve requests."""

    ready: bool
    llm_provider: str
    ollama: OllamaStatus | None = None
    event_backend: str = "memory"
    redis_ok: bool | None = None