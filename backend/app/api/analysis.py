"""Read-only analysis endpoints: rule-based log analysis of pasted text or of the logs in Loki."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, Field

from app.analysis.guides import attach_guides
from app.analysis.log_analyzer import analyze_entries, analyze_lines, lines_from_text
from app.analysis.models import LogAnalysis
from app.api.deps import KnowledgeDep, LokiReaderDep
from app.core.audit import audit_event
from app.core.exceptions import LokiQueryError, LokiUnavailableError
from app.integrations.loki_logs import (
    APPLICATION_PATTERN,
    MAX_LIMIT,
    MAX_SINCE_SECONDS,
    NAMESPACE_PATTERN,
    search_logs,
)

router = APIRouter(prefix="/api/v1/analysis", tags=["analysis"])

MAX_TEXT_CHARS = 50_000
MAX_SINCE_MINUTES = MAX_SINCE_SECONDS // 60


class AnalyzeTextRequest(BaseModel):
    """Log lines pasted by the user."""

    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    include_guides: bool = True


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn Loki integration errors into HTTP errors."""
    try:
        yield
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid log analysis parameters") from exc
    except LokiUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Loki is not available") from exc
    except LokiQueryError as exc:
        raise HTTPException(status_code=502, detail="Loki rejected the request") from exc


@router.post("/logs", response_model=LogAnalysis)
def analyze_text(body: AnalyzeTextRequest, knowledge: KnowledgeDep) -> LogAnalysis:
    """Analyse pasted log lines (at most 50000 characters, the first 1000 lines are used)."""
    analysis = analyze_lines(lines_from_text(body.text))
    if body.include_guides:
        analysis = attach_guides(analysis, knowledge)
    # The log text itself is never written to the audit log, only counts.
    audit_event(
        "log_analysis_read",
        source="text",
        lines=analysis.total_lines,
        errors=analysis.error_lines,
        signatures=len(analysis.signatures),
        guides=body.include_guides,
    )
    return analysis


@router.get("/applications/{application}/logs", response_model=LogAnalysis)
def analyze_application_logs(
    application: Annotated[str, Path(pattern=APPLICATION_PATTERN)],
    reader: LokiReaderDep,
    knowledge: KnowledgeDep,
    namespace: Annotated[str, Query(pattern=NAMESPACE_PATTERN)],
    since_minutes: Annotated[int, Query(ge=1, le=MAX_SINCE_MINUTES)] = 60,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 200,
    include_guides: bool = True,
) -> LogAnalysis:
    """Read the recent logs of one application from Loki and analyse them (read-only)."""
    with _http_errors():
        result = search_logs(
            reader, namespace, application=application, since_seconds=since_minutes * 60, limit=limit
        )
    analysis = analyze_entries(result.entries, query=result.query)
    if include_guides:
        analysis = attach_guides(analysis, knowledge)
    audit_event(
        "log_analysis_read",
        source="loki",
        namespace=namespace,
        application=application,
        lines=analysis.total_lines,
        errors=analysis.error_lines,
        signatures=len(analysis.signatures),
        guides=include_guides,
    )
    return analysis