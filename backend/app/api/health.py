"""Health check endpoints."""

from fastapi import APIRouter, Request, Response
from redis import RedisError

from app.api.deps import SettingsDep
from app.llm.health import check_ollama
from app.schemas.health import HealthResponse, ReadinessResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health(settings: SettingsDep) -> HealthResponse:
    """Liveness probe: returns 200 if the process is running."""
    return HealthResponse(status="ok", app=settings.app_name, environment=settings.app_env)


def _check_redis(request: Request) -> bool:
    """Ping Redis through the event sink. False if it cannot be reached."""
    ping = getattr(request.app.state.event_sink, "ping", None)
    if ping is None:
        return False
    try:
        return bool(ping())
    except RedisError:
        return False


@router.get("/health/ready", response_model=ReadinessResponse)
def readiness(request: Request, settings: SettingsDep, response: Response) -> ReadinessResponse:
    """Readiness probe: 200 if the LLM backend and the event store are usable, otherwise 503."""
    ready = True
    ollama = None
    if settings.llm_provider == "ollama":
        ollama = check_ollama(settings)
        ready = ollama.reachable and ollama.model_available

    redis_ok: bool | None = None
    if settings.event_backend == "redis":
        redis_ok = _check_redis(request)
        ready = ready and redis_ok

    if not ready:
        response.status_code = 503
    return ReadinessResponse(
        ready=ready,
        llm_provider=settings.llm_provider,
        ollama=ollama,
        event_backend=settings.event_backend,
        redis_ok=redis_ok,
    )