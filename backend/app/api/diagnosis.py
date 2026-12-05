"""Diagnosis endpoints: evidence-based likely causes and a proposed plan (read-only, nothing is executed)."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.analysis.diagnosis import Diagnosis
from app.analysis.pipeline import diagnose_application, diagnose_text
from app.api.deps import IncidentStoreDep, K8sReaderDep, KnowledgeDep, LokiReaderDep, NoteStoreDep, PrometheusReaderDep
from app.core.audit import audit_event
from app.core.exceptions import IncidentStoreError
from app.events.models import Environment
from app.incidents.models import Incident, IncidentCreate
from app.integrations.loki_logs import APPLICATION_PATTERN, MAX_SINCE_SECONDS, NAMESPACE_PATTERN
from app.tools.read_only import ApplicationId

router = APIRouter(prefix="/api/v1/diagnosis", tags=["diagnosis"])

MAX_TEXT_CHARS = 50_000
MAX_SINCE_MINUTES = MAX_SINCE_SECONDS // 60
Namespace = Annotated[str, StringConstraints(pattern=NAMESPACE_PATTERN)]


class DiagnoseTextRequest(BaseModel):
    """Log lines pasted by the user."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)


class DiagnosisIncidentRequest(BaseModel):
    """Diagnose one application and record the result as an incident."""

    model_config = ConfigDict(extra="forbid")

    namespace: Namespace
    application: ApplicationId
    environment: Environment
    since_minutes: int = Field(default=30, ge=1, le=MAX_SINCE_MINUTES)


def _audit(diagnosis: Diagnosis, source: str) -> None:
    audit_event(
        "diagnosis_read",
        source=source,
        namespace=diagnosis.namespace,
        application=diagnosis.application,
        status=diagnosis.status,
        root_cause=diagnosis.root_cause.id if diagnosis.root_cause else None,
        causes=len(diagnosis.causes),
        sources=",".join(diagnosis.evidence_sources),
    )


@router.get("", response_model=Diagnosis)
def get_diagnosis(
    k8s: K8sReaderDep,
    prometheus: PrometheusReaderDep,
    loki: LokiReaderDep,
    knowledge: KnowledgeDep,
    incidents: IncidentStoreDep,
    notes: NoteStoreDep,
    namespace: Annotated[str, Query(pattern=NAMESPACE_PATTERN)],
    application: Annotated[str, Query(pattern=APPLICATION_PATTERN)],
    environment: Environment | None = None,
    since_minutes: Annotated[int, Query(ge=1, le=MAX_SINCE_MINUTES)] = 30,
) -> Diagnosis:
    """Diagnose one application from its live evidence. 503 only if no evidence source can be read."""
    try:
        diagnosis = diagnose_application(
            k8s,
            prometheus,
            loki,
            namespace,
            application,
            since_seconds=since_minutes * 60,
            knowledge=knowledge,
            incidents=incidents,
            notes=notes,
            environment=environment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid diagnosis parameters") from exc
    _audit(diagnosis, "evidence")
    if diagnosis.status == "no_data":
        raise HTTPException(status_code=503, detail="No evidence source is available")
    return diagnosis


@router.post("/logs", response_model=Diagnosis)
def diagnose_logs(body: DiagnoseTextRequest, knowledge: KnowledgeDep, incidents: IncidentStoreDep) -> Diagnosis:
    """Diagnose pasted log lines (the first 1000 lines are used). No cluster is needed."""
    diagnosis = diagnose_text(body.text, knowledge=knowledge, incidents=incidents)
    _audit(diagnosis, "text")
    return diagnosis


@router.post("/incident", response_model=Incident, status_code=201)
def record_incident(
    body: DiagnosisIncidentRequest,
    k8s: K8sReaderDep,
    prometheus: PrometheusReaderDep,
    loki: LokiReaderDep,
    knowledge: KnowledgeDep,
    incidents: IncidentStoreDep,
    notes: NoteStoreDep,
) -> Incident:
    """Diagnose an application and record the root cause as a new open incident (409 if no problem was found)."""
    try:
        diagnosis = diagnose_application(
            k8s,
            prometheus,
            loki,
            body.namespace,
            body.application,
            since_seconds=body.since_minutes * 60,
            knowledge=knowledge,
            incidents=incidents,
            notes=notes,
            environment=body.environment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid diagnosis parameters") from exc
    _audit(diagnosis, "evidence")
    if diagnosis.status == "no_data":
        raise HTTPException(status_code=503, detail="No evidence source is available")
    root = diagnosis.root_cause
    if diagnosis.status != "problem_found" or root is None:
        raise HTTPException(status_code=409, detail="No problem was found, so no incident was recorded")
    data = IncidentCreate(
        title=f"{root.title} in {body.application}"[:200],
        application_id=body.application,
        environment=body.environment,
        namespace=body.namespace,
        severity=root.severity,  # type: ignore[arg-type]
        summary=diagnosis.summary,
        signature_ids=[cause.id for cause in diagnosis.causes][:10],
        findings=[line[:300] for line in root.evidence][:20],
    )
    try:
        incident = incidents.create(data)
    except IncidentStoreError as exc:
        raise HTTPException(status_code=503, detail="The incident database is not available") from exc
    audit_event(
        "incident_created",
        incident_id=incident.id,
        application_id=incident.application_id,
        environment=incident.environment,
        severity=incident.severity,
        signatures=len(incident.signature_ids),
        origin="diagnosis",
    )
    return incident