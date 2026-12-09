"""Security findings endpoints (Module 5, Step 53). They only READ Trivy JSON reports from a folder.

GET /api/v1/security/summary    totals of all reports
GET /api/v1/security/reports    the report files and the files that could not be used
GET /api/v1/security/findings   the findings (filters: severity, kind, report, fixable, q)

The reports come from a local scan (scripts/scan-local.ps1) or are copied there from a CI run. OpsPilot never starts a
scan itself. Findings name vulnerable packages of your own system, so the role operator is needed (app/auth/policy.py).
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from app.core.exceptions import SecurityReportError
from app.security.models import FindingKind, FindingPage, FindingSeverity, ReportList, SecuritySummary
from app.security.service import SecurityReportService

router = APIRouter(prefix="/api/v1/security", tags=["security"])


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn a folder problem into HTTP 503 (the path stays in the server log, not in the answer)."""
    try:
        yield
    except SecurityReportError as exc:
        raise HTTPException(status_code=503, detail="The security reports are not available") from exc


def _service(request: Request) -> SecurityReportService:
    return request.app.state.security_service


@router.get("/summary", response_model=SecuritySummary)
def get_summary(request: Request) -> SecuritySummary:
    """How many findings there are, by severity and kind, and how many have a fix."""
    with _http_errors():
        return _service(request).summary()


@router.get("/reports", response_model=ReportList)
def list_reports(request: Request) -> ReportList:
    """The Trivy report files that were read, and the files that were skipped with the reason."""
    with _http_errors():
        return _service(request).reports()


@router.get("/findings", response_model=FindingPage)
def list_findings(
    request: Request,
    severity: FindingSeverity | None = None,
    kind: FindingKind | None = None,
    report: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.json$")] = None,
    fixable: bool | None = None,
    q: Annotated[str | None, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:/@+ -]+$")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> FindingPage:
    """Findings, worst first (a finding with a fix before one without). q looks in the id, title, file and package."""
    with _http_errors():
        return _service(request).findings(
            severity=severity, kind=kind, report=report, fixable=fixable, text=q, limit=limit, offset=offset
        )
