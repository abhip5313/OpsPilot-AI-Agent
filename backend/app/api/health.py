"""Health check endpoints."""

from fastapi import APIRouter, Response

from app.api.deps import SettingsDep
from app.llm.health import check_ollama
from app.schemas.health import HealthResponse, ReadinessResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health(settings: SettingsDep) -> HealthResponse:
    """Liveness probe: returns 200 if the process is running."""
    return HealthResponse(status="ok", app=settings.app_name, environment=settings.app_env)


@router.get("/health/ready", response_model=ReadinessResponse)
def readiness(settings: SettingsDep, response: Response) -> ReadinessResponse:
    """Readiness probe: 200 if the LLM backend is usable, otherwise 503."""
    if settings.llm_provider != "ollama":
        return ReadinessResponse(ready=True, llm_provider=settings.llm_provider)

    status = check_ollama(settings)
    ready = status.reachable and status.model_available
    if not ready:
        response.status_code = 503
    return ReadinessResponse(ready=ready, llm_provider="ollama", ollama=status)
