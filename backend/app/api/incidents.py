"""Incident history endpoints: record, read, update and find similar incidents.

These endpoints only touch OpsPilot's own incident records, never the monitored infrastructure.
There is still no authentication (planned for Module 5): keep the server on localhost.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from app.api.deps import IncidentAnalyzerDep, IncidentStoreDep
from app.core.audit import audit_event
from app.core.exceptions import IncidentStoreError, RegistryStoreError
from app.events.models import Environment
from app.incidents.models import (
    APPLICATION_ID_PATTERN,
    INCIDENT_ID_PATTERN,
    SIGNATURE_ID_PATTERN,
    Incident,
    IncidentCreate,
    IncidentAnalysis,
    IncidentEvent,
    IncidentPage,
    IncidentStatus,
    IncidentUpdate,
    Severity,
    SimilarIncident,
)
from app.incidents.store import IncidentRuleError

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])

_SIGNATURE = re.compile(SIGNATURE_ID_PATTERN)
IncidentId = Annotated[str, Path(pattern=INCIDENT_ID_PATTERN)]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn store errors into HTTP errors (database details stay in the server log)."""
    try:
        yield
    except IncidentRuleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid incident request") from exc
    except IncidentStoreError as exc:
        raise HTTPException(status_code=503, detail="The incident database is not available") from exc
    except RegistryStoreError as exc:
        raise HTTPException(status_code=503, detail="The registry database is not available") from exc


@router.post("", response_model=Incident, status_code=201)
def create_incident(body: IncidentCreate, store: IncidentStoreDep) -> Incident:
    """Record a new incident (it starts as open). Secrets in the text are redacted."""
    with _http_errors():
        incident = store.create(body)
    # Free text (title, summary, findings) is not written to the audit log.
    audit_event(
        "incident_created",
        incident_id=incident.id,
        application_id=incident.application_id,
        environment=incident.environment,
        severity=incident.severity,
        signatures=len(incident.signature_ids),
    )
    return incident


@router.get("", response_model=IncidentPage)
def list_incidents(
    store: IncidentStoreDep,
    application_id: Annotated[str | None, Query(pattern=APPLICATION_ID_PATTERN)] = None,
    status: IncidentStatus | None = None,
    severity: Severity | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> IncidentPage:
    """Incidents, newest first, with optional filters."""
    with _http_errors():
        return store.list_incidents(application_id, status, severity, limit, offset)


@router.get("/similar", response_model=list[SimilarIncident])
def find_similar(
    store: IncidentStoreDep,
    signature_id: Annotated[list[str] | None, Query()] = None,
    application_id: Annotated[str | None, Query(pattern=APPLICATION_ID_PATTERN)] = None,
    environment: Environment | None = None,
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
) -> list[SimilarIncident]:
    """Past incidents that share problems (log analysis rule ids) with the ones you give."""
    ids = signature_id or []
    if not 1 <= len(ids) <= 10 or not all(_SIGNATURE.fullmatch(item) for item in ids):
        raise HTTPException(status_code=422, detail="Give 1 to 10 valid signature_id values")
    with _http_errors():
        return store.find_similar(ids, application_id=application_id, environment=environment, limit=limit)


@router.get("/{incident_id}", response_model=Incident)
def get_incident(incident_id: IncidentId, store: IncidentStoreDep) -> Incident:
    """One incident."""
    with _http_errors():
        incident = store.get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incident


@router.patch("/{incident_id}", response_model=Incident)
def update_incident(incident_id: IncidentId, body: IncidentUpdate, store: IncidentStoreDep) -> Incident:
    """Change status, severity, root cause or resolution. A resolved incident needs a resolution."""
    with _http_errors():
        incident = store.update(incident_id, body)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    audit_event(
        "incident_updated",
        incident_id=incident.id,
        status=incident.status,
        fields=sorted(body.model_dump(exclude_none=True)),
    )
    return incident


@router.get("/{incident_id}/similar", response_model=list[SimilarIncident])
def similar_to_incident(
    incident_id: IncidentId,
    store: IncidentStoreDep,
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
) -> list[SimilarIncident]:
    """Past incidents similar to this one (the same problems, application and environment count)."""
    with _http_errors():
        incident = store.get(incident_id)
        if incident is None:
            raise HTTPException(status_code=404, detail="Incident not found")
        return store.find_similar(
            incident.signature_ids,
            application_id=incident.application_id,
            environment=incident.environment,
            limit=limit,
            exclude_id=incident.id,
        )

@router.get("/{incident_id}/events", response_model=list[IncidentEvent])
def list_incident_events(
    incident_id: IncidentId,
    store: IncidentStoreDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[IncidentEvent]:
    """The events that were correlated into this incident, oldest first."""
    with _http_errors():
        events = store.list_events(incident_id, limit)
    if events is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return events


@router.post("/{incident_id}/analyze", response_model=IncidentAnalysis, status_code=201)
def analyze_incident(incident_id: IncidentId, analyzer: IncidentAnalyzerDep) -> IncidentAnalysis:
    """Run the root cause analysis of this incident now and keep the result.

    Read-only: it reads pods, events, metrics and logs of the application. The plan only proposes, nothing is executed.
    It can take several seconds. A problem with the analysis itself is returned as an analysis with status failed.
    """
    with _http_errors():
        analysis = analyzer.analyze(incident_id, "manual")
    if analysis is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return analysis


@router.get("/{incident_id}/analyses", response_model=list[IncidentAnalysis])
def list_incident_analyses(
    incident_id: IncidentId,
    store: IncidentStoreDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 5,
) -> list[IncidentAnalysis]:
    """The root cause analyses of this incident, newest first."""
    with _http_errors():
        analyses = store.list_analyses(incident_id, limit)
    if analyses is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return analyses
