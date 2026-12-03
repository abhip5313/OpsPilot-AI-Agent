"""Read-only log endpoints backed by Loki."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.api.deps import LokiReaderDep
from app.core.audit import audit_event
from app.core.exceptions import LokiQueryError, LokiUnavailableError
from app.integrations.loki_events import search_events
from app.integrations.loki_logs import (
    APPLICATION_PATTERN,
    CONTAINER_PATTERN,
    MAX_CONTAINS_CHARS,
    MAX_LIMIT,
    MAX_SINCE_SECONDS,
    NAMESPACE_PATTERN,
    POD_PATTERN,
    search_logs,
)
from app.integrations.loki_models import EventSearchResult, LogSearchResult

router = APIRouter(prefix="/api/v1/logs", tags=["logs"])

MAX_SINCE_MINUTES = MAX_SINCE_SECONDS // 60


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn Loki integration errors into HTTP errors."""
    try:
        yield
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid log search parameters") from exc
    except LokiUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Loki is not available") from exc
    except LokiQueryError as exc:
        raise HTTPException(status_code=502, detail="Loki rejected the request") from exc


@router.get("/search", response_model=LogSearchResult)
def search(
    reader: LokiReaderDep,
    namespace: Annotated[str, Query(pattern=NAMESPACE_PATTERN)],
    application: Annotated[str | None, Query(pattern=APPLICATION_PATTERN)] = None,
    pod: Annotated[str | None, Query(pattern=POD_PATTERN)] = None,
    container: Annotated[str | None, Query(pattern=CONTAINER_PATTERN)] = None,
    contains: Annotated[str | None, Query(min_length=1, max_length=MAX_CONTAINS_CHARS)] = None,
    since_minutes: Annotated[int, Query(ge=1, le=MAX_SINCE_MINUTES)] = 15,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> LogSearchResult:
    """Search logs of one namespace (secrets redacted). Result is sorted oldest first."""
    with _http_errors():
        result = search_logs(
            reader,
            namespace,
            application=application,
            pod=pod,
            container=container,
            contains=contains,
            since_seconds=since_minutes * 60,
            limit=limit,
        )
    audit_event(
        "logs_search_read",
        namespace=namespace,
        application=application,
        pod=pod,
        limit=limit,
        count=result.count,
        text_filter=contains is not None,
    )
    return result


@router.get("/applications", response_model=list[str])
def list_applications(reader: LokiReaderDep) -> list[str]:
    """List the application IDs that currently have logs in Loki."""
    with _http_errors():
        return reader.label_values("application")


@router.get("/events", response_model=EventSearchResult)
def search_kubernetes_events(
    reader: LokiReaderDep,
    namespace: Annotated[str, Query(pattern=NAMESPACE_PATTERN)],
    application: Annotated[str | None, Query(pattern=APPLICATION_PATTERN)] = None,
    pod: Annotated[str | None, Query(pattern=POD_PATTERN)] = None,
    contains: Annotated[str | None, Query(min_length=1, max_length=MAX_CONTAINS_CHARS)] = None,
    warnings_only: bool = False,
    since_minutes: Annotated[int, Query(ge=1, le=MAX_SINCE_MINUTES)] = 60,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> EventSearchResult:
    """Search Kubernetes events of one namespace stored in Loki. Sorted oldest first."""
    with _http_errors():
        result = search_events(
            reader,
            namespace,
            application=application,
            pod=pod,
            contains=contains,
            warnings_only=warnings_only,
            since_seconds=since_minutes * 60,
            limit=limit,
        )
    audit_event(
        "logs_events_read",
        namespace=namespace,
        application=application,
        pod=pod,
        warnings_only=warnings_only,
        limit=limit,
        count=result.count,
        text_filter=contains is not None,
    )
    return result