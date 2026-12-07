"""Webhook receivers."""

import json
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from redis import RedisError
from starlette.concurrency import run_in_threadpool

from app.api.deps import EventSinkDep, RegistryStoreDep, SettingsDep
from app.core.audit import audit_event
from app.core.exceptions import RegistryStoreError
from app.core.security import verify_github_signature
from app.events.github import (
    InvalidPayloadError,
    UnknownApplicationError,
    UnsupportedEventError,
    parse_github_event,
)

MAX_BODY_BYTES = 2_000_000
MAX_DELIVERY_ID_CHARS = 100

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


@router.post("/github")
async def github_webhook(
    request: Request,
    settings: SettingsDep,
    sink: EventSinkDep,
    registry: RegistryStoreDep,
    x_github_event: Annotated[str | None, Header()] = None,
    x_hub_signature_256: Annotated[str | None, Header()] = None,
    x_github_delivery: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Receive a GitHub webhook, verify it, and turn it into an OpsPilot event."""
    secret = settings.github_webhook_secret
    if secret is None or not secret.get_secret_value():
        raise HTTPException(status_code=503, detail="GitHub webhook is not configured")

    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Payload too large")

    if not verify_github_signature(secret, body, x_hub_signature_256):
        audit_event("webhook_rejected", source="github", reason="bad_signature")
        raise HTTPException(status_code=401, detail="Invalid signature")

    if not x_github_event:
        raise HTTPException(status_code=400, detail="Missing X-GitHub-Event header")
    if not x_github_delivery or len(x_github_delivery) > MAX_DELIVERY_ID_CHARS:
        raise HTTPException(status_code=400, detail="Missing or invalid X-GitHub-Delivery header")

    if x_github_event == "ping":
        return JSONResponse(status_code=200, content={"status": "pong"})

    try:
        payload: Any = json.loads(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Body is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")

    try:
        event = await run_in_threadpool(parse_github_event, x_github_event, x_github_delivery, payload, registry)
    except UnsupportedEventError:
        return JSONResponse(status_code=202, content={"status": "ignored", "reason": "unsupported event"})
    except UnknownApplicationError as exc:
        audit_event("webhook_ignored", source="github", reason="unknown_application", repository=str(exc))
        return JSONResponse(status_code=202, content={"status": "ignored", "reason": "unknown application"})
    except InvalidPayloadError as exc:
        raise HTTPException(status_code=400, detail="Invalid payload") from exc
    except RegistryStoreError as exc:
        # 503 makes GitHub redeliver the event later instead of losing it.
        audit_event("webhook_failed", source="github", reason="registry_unavailable")
        raise HTTPException(status_code=503, detail="Application registry unavailable, retry later") from exc

    try:
        is_new = await run_in_threadpool(sink.publish, event)
    except RedisError as exc:
        # 503 makes GitHub redeliver the event later instead of losing it.
        audit_event("webhook_failed", source="github", reason="event_store_unavailable")
        raise HTTPException(status_code=503, detail="Event store unavailable, retry later") from exc

    if not is_new:
        return JSONResponse(status_code=200, content={"status": "duplicate"})

    audit_event(
        "event_received",
        source="github",
        event_type=event.event_type,
        application_id=event.application_id,
        event_id=event.event_id,
        severity=event.severity_hint,
    )
    return JSONResponse(status_code=202, content={"status": "accepted", "event_id": event.event_id})