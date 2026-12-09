"""Dashboard endpoints (Module 5, Step 46). All of them only READ, so the role viewer is enough.

GET /api/v1/dashboard/overview      numbers of the overview page
GET /api/v1/dashboard/applications  every application with its state
GET /api/v1/dashboard/stream        live updates (Server-Sent Events)

A browser's EventSource cannot send the Authorization header, so the React app reads the stream with fetch()
(Step 47). The token is never put in the URL: URLs end up in logs and in the browser history.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from app.auth.deps import _bearer as bearer_token
from app.auth.models import Role, role_allows
from app.core.exceptions import AlertStoreError, ApprovalStoreError, IncidentStoreError, RegistryStoreError
from app.dashboard.models import ApplicationHealthPage, Overview
from app.dashboard.service import DashboardService
from app.dashboard.stream import StreamLimiter, overview_stream
from app.events.models import Environment

router = APIRouter(prefix="/api/v1/dashboard", tags=["dashboard"])


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn store errors into HTTP 503 (database details stay in the server log)."""
    try:
        yield
    except (IncidentStoreError, AlertStoreError, ApprovalStoreError, RegistryStoreError) as exc:
        raise HTTPException(status_code=503, detail="The dashboard data is not available") from exc


def _service(request: Request) -> DashboardService:
    return request.app.state.dashboard_service


@router.get("/overview", response_model=Overview)
def get_overview(request: Request) -> Overview:
    """Incident, alert, approval and registry numbers, the health of the whole system and the newest incidents."""
    with _http_errors():
        return _service(request).overview()


@router.get("/applications", response_model=ApplicationHealthPage)
def get_applications(request: Request, environment: Environment | None = None) -> ApplicationHealthPage:
    """Every registered application with its state: healthy, degraded (active incident), critical, or inactive."""
    with _http_errors():
        return _service(request).applications(environment)


@router.get("/stream")
async def stream(request: Request) -> StreamingResponse:
    """Live updates. The first message is the current overview; later ones are sent only when something changed."""
    settings = request.app.state.settings
    limiter: StreamLimiter = request.app.state.stream_limiter
    lease = limiter.acquire()
    if lease is None:
        raise HTTPException(status_code=429, detail="Too many live connections", headers={"Retry-After": "10"})
    service = _service(request)
    token = bearer_token(request) if settings.auth_enabled else None

    async def still_allowed() -> bool:
        auth = request.app.state.auth_service
        if not settings.auth_enabled or auth is None:
            return True
        user = await run_in_threadpool(auth.user_for_token, token) if token else None
        return user is not None and role_allows(user.role, Role.VIEWER)

    async def load_overview() -> Overview:
        return await run_in_threadpool(service.overview)

    generator = overview_stream(
        is_disconnected=request.is_disconnected,
        load_overview=load_overview,
        still_allowed=still_allowed,
        release=lambda: limiter.release(lease),
        poll_seconds=settings.dashboard_stream_poll_seconds,
        max_seconds=settings.dashboard_stream_max_seconds,
        heartbeat_seconds=settings.dashboard_heartbeat_seconds,
    )
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
