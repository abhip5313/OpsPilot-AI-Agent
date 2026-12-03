"""Read-only metrics endpoints backed by Prometheus."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.api.deps import PrometheusReaderDep
from app.core.audit import audit_event
from app.core.exceptions import PrometheusQueryError, PrometheusUnavailableError
from app.integrations.prometheus_models import MetricSnapshot, TargetInfo
from app.integrations.prometheus_snapshot import NAMESPACE_PATTERN, build_metric_snapshot

router = APIRouter(prefix="/api/v1/metrics", tags=["metrics"])

NamespaceQuery = Annotated[str, Query(pattern=NAMESPACE_PATTERN)]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn Prometheus integration errors into HTTP errors."""
    try:
        yield
    except PrometheusUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Prometheus is not available") from exc
    except PrometheusQueryError as exc:
        raise HTTPException(status_code=502, detail="Prometheus rejected the request") from exc


@router.get("/targets", response_model=list[TargetInfo])
def list_targets(reader: PrometheusReaderDep) -> list[TargetInfo]:
    """List Prometheus scrape targets and whether each one is up."""
    with _http_errors():
        return reader.list_targets()


@router.get("/snapshot", response_model=MetricSnapshot)
def get_snapshot(namespace: NamespaceQuery, reader: PrometheusReaderDep) -> MetricSnapshot:
    """Return restarts, OOMKilled, memory, CPU and replica evidence for one namespace."""
    with _http_errors():
        snapshot = build_metric_snapshot(reader, namespace)
    audit_event("metrics_snapshot_read", namespace=namespace, findings=len(snapshot.findings))
    return snapshot