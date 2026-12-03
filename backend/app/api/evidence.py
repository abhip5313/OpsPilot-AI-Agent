"""Read-only evidence endpoint: logs, events, metrics and pod status of one application."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.api.deps import K8sReaderDep, LokiReaderDep, PrometheusReaderDep
from app.core.audit import audit_event
from app.evidence.collector import collect_evidence
from app.evidence.models import EvidenceBundle
from app.integrations.loki_logs import APPLICATION_PATTERN, MAX_SINCE_SECONDS, NAMESPACE_PATTERN

router = APIRouter(prefix="/api/v1/evidence", tags=["evidence"])

MAX_SINCE_MINUTES = MAX_SINCE_SECONDS // 60


@router.get("/bundle", response_model=EvidenceBundle)
def get_bundle(
    k8s: K8sReaderDep,
    prometheus: PrometheusReaderDep,
    loki: LokiReaderDep,
    namespace: Annotated[str, Query(pattern=NAMESPACE_PATTERN)],
    application: Annotated[str, Query(pattern=APPLICATION_PATTERN)],
    since_minutes: Annotated[int, Query(ge=1, le=MAX_SINCE_MINUTES)] = 30,
) -> EvidenceBundle:
    """Collect the evidence of one application. 503 only if no source at all can be read."""
    try:
        bundle = collect_evidence(k8s, prometheus, loki, namespace, application, since_seconds=since_minutes * 60)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid evidence parameters") from exc
    audit_event(
        "evidence_bundle_read",
        namespace=namespace,
        application=application,
        sources=",".join(bundle.available_sources),
        findings=len(bundle.findings),
    )
    if not bundle.available_sources:
        raise HTTPException(status_code=503, detail="No evidence source is available")
    return bundle