"""Incident report endpoint: everything known about one incident, as JSON or as Markdown text.

The report is built from stored facts only (incident, events, analyses, approvals, executions, verifications).
It changes nothing and can be read at any time, also while the incident is still open.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query
from fastapi.responses import PlainTextResponse

from app.api.deps import ReportBuilderDep
from app.core.exceptions import (
    ApprovalStoreError,
    AuditStoreError,
    ExecutionStoreError,
    IncidentStoreError,
    VerificationStoreError,
)
from app.incidents.models import INCIDENT_ID_PATTERN
from app.reports.markdown import render_markdown
from app.reports.models import IncidentReport

router = APIRouter(prefix="/api/v1", tags=["reports"])

IncidentId = Annotated[str, Path(pattern=INCIDENT_ID_PATTERN)]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn store errors into HTTP errors (database details stay in the server log)."""
    try:
        yield
    except (IncidentStoreError, ApprovalStoreError, ExecutionStoreError, VerificationStoreError, AuditStoreError) as exc:
        raise HTTPException(status_code=503, detail="A database needed for the report is not available") from exc


@router.get("/incidents/{incident_id}/report", response_model=None)
def incident_report(
    incident_id: IncidentId,
    builder: ReportBuilderDep,
    format: Annotated[Literal["json", "markdown"], Query()] = "json",
) -> IncidentReport | PlainTextResponse:
    """The report of an incident. format=markdown returns text/markdown for people."""
    with _http_errors():
        report = builder.build(incident_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    if format == "markdown":
        return PlainTextResponse(render_markdown(report), media_type="text/markdown; charset=utf-8")
    return report