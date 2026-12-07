"""Audit log endpoint: read the audit records that were kept in the database. Read-only."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.api.deps import AuditStoreDep
from app.audit.models import AuditPage
from app.core.exceptions import AuditStoreError
from app.incidents.models import INCIDENT_ID_PATTERN

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn store errors into HTTP errors (database details stay in the server log)."""
    try:
        yield
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid audit request") from exc
    except AuditStoreError as exc:
        raise HTTPException(status_code=503, detail="The audit database is not available") from exc


@router.get("", response_model=AuditPage)
def list_audit(
    store: AuditStoreDep,
    event: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_]{1,63}$")] = None,
    incident_id: Annotated[str | None, Query(pattern=INCIDENT_ID_PATTERN)] = None,
    application_id: Annotated[str | None, Query(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditPage:
    """Audit records, newest first. Filter by event name, incident or application."""
    with _http_errors():
        return store.list_events(event, incident_id, application_id, limit, offset)