"""Incident database (SQLAlchemy). SQLite file now; the same code runs on PostgreSQL later.

The store has its own small set of operations (create, read, list, update, find similar) and no delete:
history is kept. Free text is redacted before it is saved. The database is opened on first use, so the
API starts even if the database file is not reachable; every database failure becomes IncidentStoreError.

Similar incidents are found by the problems they share (the ids of the log analysis rules), with a small
bonus for the same application and environment. It is rule-based on purpose: every score can be explained.
"""

import re
import threading
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol, TypeVar

from sqlalchemy import JSON, DateTime, Integer, String, Text, create_engine, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.exceptions import IncidentStoreError
from app.core.redact import redact_secrets
from app.incidents.models import (
    Incident,
    IncidentCreate,
    IncidentPage,
    IncidentStatus,
    IncidentUpdate,
    IncidentAnalysis,
    IncidentEvent,
    IncidentTrigger,
    NewAnalysis,
    RecordedEvent,
    SimilarIncident,
)

T = TypeVar("T")

MAX_PAGE = 100
MAX_SIMILAR = 10
MAX_SIGNATURES = 10
MAX_FINDINGS = 20
MAX_EVENT_PAGE = 200
MIN_WINDOW_SECONDS = 60
MAX_WINDOW_SECONDS = 86_400
SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}
MAX_SIMILARITY_SCAN = 500
SAME_PROBLEMS_WEIGHT = 0.7
SAME_APPLICATION_BONUS = 0.2
SAME_ENVIRONMENT_BONUS = 0.1
_ALLOWED_URL = re.compile(r"^(sqlite://|sqlite:///\S+|postgresql\+psycopg://\S+)$")


class IncidentRuleError(ValueError):
    """The change breaks a rule of the incident life cycle (the message is safe to show)."""


class IncidentStore(Protocol):
    """What the rest of OpsPilot may ask of the incident history."""

    def create(self, data: IncidentCreate) -> Incident: ...

    def get(self, incident_id: str) -> Incident | None: ...

    def list_incidents(
        self,
        application_id: str | None = None,
        status: IncidentStatus | None = None,
        severity: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> IncidentPage: ...

    def count_by_status_and_severity(self) -> dict[tuple[str, str], int]: ...

    def update(self, incident_id: str, data: IncidentUpdate) -> Incident | None: ...

    def find_similar(
        self,
        signature_ids: Sequence[str],
        application_id: str | None = None,
        environment: str | None = None,
        limit: int = 5,
        exclude_id: str | None = None,
    ) -> list[SimilarIncident]: ...

    def record_event(self, trigger: IncidentTrigger, window_seconds: int) -> RecordedEvent: ...

    def list_events(self, incident_id: str, limit: int = 100) -> list[IncidentEvent] | None: ...

    def save_analysis(
        self, incident_id: str, data: NewAnalysis, root_cause: str | None = None
    ) -> IncidentAnalysis | None: ...

    def list_analyses(self, incident_id: str, limit: int = 10) -> list[IncidentAnalysis] | None: ...

    def close(self) -> None: ...


class Base(DeclarativeBase):
    pass


class IncidentRow(Base):
    """Table incidents. seq gives a reliable order (newest = highest)."""

    __tablename__ = "incidents"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    application_id: Mapped[str] = mapped_column(String(64), index=True)
    environment: Mapped[str] = mapped_column(String(16))
    namespace: Mapped[str | None] = mapped_column(String(63), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    summary: Mapped[str] = mapped_column(Text)
    signature_ids: Mapped[list[str]] = mapped_column(JSON)
    findings: Mapped[list[str]] = mapped_column(JSON)
    root_cause: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IncidentEventRow(Base):
    """Table incident_events: which events were correlated into which incident (one row per event id)."""

    __tablename__ = "incident_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    incident_id: Mapped[str] = mapped_column(String(36), index=True)
    event_type: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))
    signature_id: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(16))
    cause_rank: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IncidentAnalysisRow(Base):
    """Table incident_analyses: every root cause analysis of an incident, with the full diagnosis as JSON."""

    __tablename__ = "incident_analyses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    incident_id: Mapped[str] = mapped_column(String(36), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    trigger: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(24))
    root_cause_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    confidence: Mapped[str | None] = mapped_column(String(8), nullable=True)
    summary: Mapped[str] = mapped_column(Text)
    diagnosis: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)


def _redact_tree(value: Any) -> Any:
    """Redact secrets in every text of a nested structure (the diagnosis contains evidence lines from logs)."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, list):
        return [_redact_tree(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_tree(item) for key, item in value.items()}
    return value


def _to_analysis(row: IncidentAnalysisRow) -> IncidentAnalysis:
    return IncidentAnalysis(
        id=row.id,
        incident_id=row.incident_id,
        created_at=_aware(row.created_at),
        trigger=row.trigger,
        status=row.status,
        root_cause_id=row.root_cause_id,
        confidence=row.confidence,
        summary=row.summary,
        diagnosis=row.diagnosis,
        error=row.error,
    )


def _count_events(session: Session, incident_id: str) -> int:
    count = session.scalar(
        select(func.count()).select_from(IncidentEventRow).where(IncidentEventRow.incident_id == incident_id)
    )
    return count or 0


def _aware(value: datetime) -> datetime:
    """SQLite returns time stamps without a time zone; everything is stored as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _to_incident(row: IncidentRow) -> Incident:
    return Incident(
        id=row.id,
        title=row.title,
        application_id=row.application_id,
        environment=row.environment,
        namespace=row.namespace,
        severity=row.severity,
        status=row.status,
        summary=row.summary,
        signature_ids=list(row.signature_ids or []),
        findings=list(row.findings or []),
        root_cause=row.root_cause,
        resolution=row.resolution,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
        resolved_at=_aware(row.resolved_at) if row.resolved_at is not None else None,
    )


class SqlIncidentStore:
    """IncidentStore on a SQLAlchemy database."""

    def __init__(self, database_url: str) -> None:
        """Raises ValueError for an unsupported URL. No connection is made here."""
        if not _ALLOWED_URL.fullmatch(database_url):
            raise ValueError("DATABASE_URL must start with sqlite:/// or postgresql+psycopg://")
        self._url = make_url(database_url)
        options: dict[str, Any] = {}
        if self._url.get_backend_name() == "sqlite":
            options["connect_args"] = {"check_same_thread": False}
            if not self._url.database or self._url.database == ":memory:":
                options["poolclass"] = StaticPool  # one shared connection, otherwise every thread gets an empty database
        self._engine = create_engine(self._url, **options)
        self._sessions = sessionmaker(self._engine, expire_on_commit=False)
        self._ready = False
        self._record_lock = threading.Lock()
        self._lock = threading.Lock()

    # ---- internals ----

    def _ensure_ready(self) -> None:
        with self._lock:
            if self._ready:
                return
            if self._url.get_backend_name() == "sqlite" and self._url.database and self._url.database != ":memory:":
                Path(self._url.database).parent.mkdir(parents=True, exist_ok=True)
            Base.metadata.create_all(self._engine)
            self._ready = True

    def _run(self, action: Callable[[Session], T]) -> T:
        try:
            self._ensure_ready()
            with self._sessions.begin() as session:  # commits on success, rolls back on any error
                return action(session)
        except (SQLAlchemyError, OSError) as exc:
            raise IncidentStoreError("Incident database operation failed") from exc

    # ---- IncidentStore ----

    def create(self, data: IncidentCreate) -> Incident:
        now = datetime.now(timezone.utc)
        row = IncidentRow(
            id=str(uuid.uuid4()),
            title=redact_secrets(data.title),
            application_id=data.application_id,
            environment=data.environment,
            namespace=data.namespace,
            severity=data.severity,
            status=IncidentStatus.OPEN.value,
            summary=redact_secrets(data.summary),
            signature_ids=list(data.signature_ids),
            findings=[redact_secrets(text) for text in data.findings],
            root_cause=None,
            resolution=None,
            created_at=now,
            updated_at=now,
            resolved_at=None,
        )

        def action(session: Session) -> Incident:
            session.add(row)
            session.flush()
            return _to_incident(row)

        return self._run(action)

    def get(self, incident_id: str) -> Incident | None:
        def action(session: Session) -> Incident | None:
            row = session.scalars(select(IncidentRow).where(IncidentRow.id == incident_id)).first()
            return _to_incident(row) if row is not None else None

        return self._run(action)

    def list_incidents(
        self,
        application_id: str | None = None,
        status: IncidentStatus | None = None,
        severity: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> IncidentPage:
        """Incidents, newest first. Raises ValueError for a limit outside 1 to 100 or a negative offset."""
        if not 1 <= limit <= MAX_PAGE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise ValueError("offset must not be negative")

        def action(session: Session) -> IncidentPage:
            rows_query = select(IncidentRow)
            count_query = select(func.count()).select_from(IncidentRow)
            if application_id is not None:
                rows_query = rows_query.where(IncidentRow.application_id == application_id)
                count_query = count_query.where(IncidentRow.application_id == application_id)
            if status is not None:
                rows_query = rows_query.where(IncidentRow.status == status.value)
                count_query = count_query.where(IncidentRow.status == status.value)
            if severity is not None:
                rows_query = rows_query.where(IncidentRow.severity == severity)
                count_query = count_query.where(IncidentRow.severity == severity)
            total = session.scalar(count_query) or 0
            rows = session.scalars(rows_query.order_by(IncidentRow.seq.desc()).limit(limit).offset(offset)).all()
            items = [_to_incident(row) for row in rows]
            return IncidentPage(total=total, count=len(items), items=items)

        return self._run(action)

    def count_by_status_and_severity(self) -> dict[tuple[str, str], int]:
        """How many incidents there are for every (status, severity) pair, in ONE grouped query (the overview uses it)."""

        def action(session: Session) -> dict[tuple[str, str], int]:
            rows = session.execute(
                select(IncidentRow.status, IncidentRow.severity, func.count()).group_by(IncidentRow.status, IncidentRow.severity)
            ).all()
            return {(status, severity): int(count) for status, severity, count in rows}

        return self._run(action)

    def update(self, incident_id: str, data: IncidentUpdate) -> Incident | None:
        """Change status, severity, root cause or resolution. Returns None if the incident does not exist.

        Raises:
            IncidentRuleError: an incident cannot be resolved without a resolution.
        """

        def action(session: Session) -> Incident | None:
            row = session.scalars(select(IncidentRow).where(IncidentRow.id == incident_id)).first()
            if row is None:
                return None
            root_cause = redact_secrets(data.root_cause) if data.root_cause is not None else row.root_cause
            resolution = redact_secrets(data.resolution) if data.resolution is not None else row.resolution
            status = data.status.value if data.status is not None else row.status
            if status == IncidentStatus.RESOLVED.value and not (resolution and resolution.strip()):
                raise IncidentRuleError("A resolved incident needs a resolution")
            now = datetime.now(timezone.utc)
            if data.severity is not None:
                row.severity = data.severity
            row.root_cause = root_cause
            row.resolution = resolution
            if status != row.status:
                if status == IncidentStatus.RESOLVED.value:
                    row.resolved_at = now
                elif row.status == IncidentStatus.RESOLVED.value:
                    row.resolved_at = None  # re-opened
                row.status = status
            row.updated_at = now
            session.flush()
            return _to_incident(row)

        return self._run(action)

    def find_similar(
        self,
        signature_ids: Sequence[str],
        application_id: str | None = None,
        environment: str | None = None,
        limit: int = 5,
        exclude_id: str | None = None,
    ) -> list[SimilarIncident]:
        """Past incidents that share at least one problem, best match first.

        score = 0.7 x (shared problems / all problems of both) + 0.2 for the same application
        + 0.1 for the same environment. Incidents without a shared problem are never returned.

        Raises:
            ValueError: limit is not 1 to 10.
        """
        if not 1 <= limit <= MAX_SIMILAR:
            raise ValueError(f"limit must be between 1 and {MAX_SIMILAR}")
        wanted = set(signature_ids)
        if not wanted:
            return []

        def action(session: Session) -> list[SimilarIncident]:
            rows = session.scalars(select(IncidentRow).order_by(IncidentRow.seq.desc()).limit(MAX_SIMILARITY_SCAN)).all()
            found: list[tuple[float, int, SimilarIncident]] = []
            for row in rows:
                if row.id == exclude_id:
                    continue
                have = set(row.signature_ids or [])
                shared = wanted & have
                if not shared:
                    continue
                score = SAME_PROBLEMS_WEIGHT * len(shared) / len(wanted | have)
                reasons = [f"same problems: {', '.join(sorted(shared))}"]
                if application_id is not None and row.application_id == application_id:
                    score += SAME_APPLICATION_BONUS
                    reasons.append("same application")
                if environment is not None and row.environment == environment:
                    score += SAME_ENVIRONMENT_BONUS
                    reasons.append("same environment")
                if row.resolution:
                    reasons.append("has a recorded resolution")
                found.append((score, row.seq, SimilarIncident(incident=_to_incident(row), score=round(score, 3), reasons=reasons)))
            found.sort(key=lambda item: (item[0], item[1]), reverse=True)
            return [item[2] for item in found[:limit]]

        return self._run(action)

    def close(self) -> None:
        """Release the database connections."""
        self._engine.dispose()

    # ---- root cause analyses ----

    def save_analysis(
        self, incident_id: str, data: NewAnalysis, root_cause: str | None = None
    ) -> IncidentAnalysis | None:
        """Keep one analysis of an incident. None if the incident does not exist.

        If root_cause is given and the incident has none yet, it is written to the incident. A root cause that a
        person wrote is never replaced. updated_at of the incident is not changed, so analysing does not extend
        the time in which new events join the incident. Secrets in the diagnosis are redacted.
        """
        now = datetime.now(timezone.utc)

        def action(session: Session) -> IncidentAnalysis | None:
            incident = session.scalars(select(IncidentRow).where(IncidentRow.id == incident_id)).first()
            if incident is None:
                return None
            if root_cause and not incident.root_cause:
                incident.root_cause = redact_secrets(root_cause)[:2000]
            row = IncidentAnalysisRow(
                id=str(uuid.uuid4()),
                incident_id=incident_id,
                created_at=now,
                trigger=data.trigger,
                status=data.status,
                root_cause_id=data.root_cause_id,
                confidence=data.confidence,
                summary=redact_secrets(data.summary),
                diagnosis=_redact_tree(data.diagnosis) if data.diagnosis is not None else None,
                error=data.error,
            )
            session.add(row)
            session.flush()
            return _to_analysis(row)

        return self._run(action)

    def list_analyses(self, incident_id: str, limit: int = 10) -> list[IncidentAnalysis] | None:
        """The analyses of an incident, newest first. None if the incident does not exist.

        Raises:
            ValueError: limit is not 1 to 50.
        """
        if not 1 <= limit <= 50:
            raise ValueError("limit must be between 1 and 50")

        def action(session: Session) -> list[IncidentAnalysis] | None:
            incident = session.scalars(select(IncidentRow).where(IncidentRow.id == incident_id)).first()
            if incident is None:
                return None
            rows = session.scalars(
                select(IncidentAnalysisRow)
                .where(IncidentAnalysisRow.incident_id == incident_id)
                .order_by(IncidentAnalysisRow.created_at.desc(), IncidentAnalysisRow.id.desc())
                .limit(limit)
            ).all()
            return [_to_analysis(item) for item in rows]

        return self._run(action)

    # ---- events become incidents ----

    def record_event(self, trigger: IncidentTrigger, window_seconds: int) -> RecordedEvent:
        """Record a problem event in the open incident of its application and environment, or open a new one.

        Correlation rule: an incident that is open or investigating, of the same application and environment, that
        was last changed less than window_seconds ago, takes the event. Resolved incidents are never reused.
        Adding an event can add its problem and finding (at most 10 and 20 per incident), raise the severity and,
        if the event is a stronger cause than the ones seen so far, replace the title.

        The same event id twice (a retry after a crash) changes nothing and is reported as a duplicate. The
        find-or-create runs under a lock, so concurrent threads never open two incidents for one problem. Several
        worker processes need a database lock instead (PostgreSQL); run one worker for now.

        Raises:
            ValueError: window_seconds is not 60 to 86400.
        """
        if not MIN_WINDOW_SECONDS <= window_seconds <= MAX_WINDOW_SECONDS:
            raise ValueError(f"window_seconds must be between {MIN_WINDOW_SECONDS} and {MAX_WINDOW_SECONDS}")
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=window_seconds)

        def action(session: Session) -> RecordedEvent:
            seen = session.get(IncidentEventRow, trigger.event_id)
            if seen is not None:
                known = session.scalars(select(IncidentRow).where(IncidentRow.id == seen.incident_id)).first()
                if known is not None:
                    return RecordedEvent(
                        incident=_to_incident(known),
                        created=False,
                        duplicate=True,
                        event_count=_count_events(session, known.id),
                    )

            row = session.scalars(
                select(IncidentRow)
                .where(
                    IncidentRow.application_id == trigger.application_id,
                    IncidentRow.environment == trigger.environment,
                    IncidentRow.status.in_([IncidentStatus.OPEN.value, IncidentStatus.INVESTIGATING.value]),
                    IncidentRow.updated_at >= cutoff,
                )
                .order_by(IncidentRow.seq.desc())
            ).first()
            finding = redact_secrets(trigger.finding)
            created = row is None
            new_problem = True
            severity_raised = False
            previous_severity: str | None = None
            if row is None:
                row = IncidentRow(
                    id=str(uuid.uuid4()),
                    title=redact_secrets(trigger.title),
                    application_id=trigger.application_id,
                    environment=trigger.environment,
                    namespace=trigger.namespace,
                    severity=trigger.severity,
                    status=IncidentStatus.OPEN.value,
                    summary=finding,
                    signature_ids=[trigger.signature_id],
                    findings=[finding],
                    root_cause=None,
                    resolution=None,
                    created_at=now,
                    updated_at=now,
                    resolved_at=None,
                )
                session.add(row)
            else:
                signature_ids = list(row.signature_ids or [])
                new_problem = trigger.signature_id not in signature_ids and len(signature_ids) < MAX_SIGNATURES
                if trigger.signature_id not in signature_ids and len(signature_ids) < MAX_SIGNATURES:
                    signature_ids.append(trigger.signature_id)
                findings = list(row.findings or [])
                if finding not in findings and len(findings) < MAX_FINDINGS:
                    findings.append(finding)
                row.signature_ids = signature_ids  # new lists, so the JSON change is saved
                row.findings = findings
                if SEVERITY_ORDER.get(trigger.severity, 0) > SEVERITY_ORDER.get(row.severity, 0):
                    previous_severity = row.severity
                    severity_raised = True
                    row.severity = trigger.severity
                top_rank = session.scalar(
                    select(func.max(IncidentEventRow.cause_rank)).where(IncidentEventRow.incident_id == row.id)
                )
                if top_rank is None or trigger.cause_rank > top_rank:
                    row.title = redact_secrets(trigger.title)
                if trigger.namespace and not row.namespace:
                    row.namespace = trigger.namespace
                row.updated_at = now
            session.flush()
            session.add(
                IncidentEventRow(
                    event_id=trigger.event_id,
                    incident_id=row.id,
                    event_type=trigger.event_type,
                    source=trigger.source,
                    signature_id=trigger.signature_id,
                    severity=trigger.severity,
                    cause_rank=trigger.cause_rank,
                    created_at=now,
                )
            )
            session.flush()
            return RecordedEvent(
                incident=_to_incident(row),
                created=created,
                new_problem=new_problem,
                severity_raised=severity_raised,
                previous_severity=previous_severity,
                duplicate=False,
                event_count=_count_events(session, row.id),
            )

        with self._record_lock:
            return self._run(action)

    def list_events(self, incident_id: str, limit: int = 100) -> list[IncidentEvent] | None:
        """The events of an incident, oldest first. None if the incident does not exist.

        Raises:
            ValueError: limit is not 1 to 200.
        """
        if not 1 <= limit <= MAX_EVENT_PAGE:
            raise ValueError(f"limit must be between 1 and {MAX_EVENT_PAGE}")

        def action(session: Session) -> list[IncidentEvent] | None:
            incident = session.scalars(select(IncidentRow).where(IncidentRow.id == incident_id)).first()
            if incident is None:
                return None
            rows = session.scalars(
                select(IncidentEventRow)
                .where(IncidentEventRow.incident_id == incident_id)
                .order_by(IncidentEventRow.created_at, IncidentEventRow.event_id)
                .limit(limit)
            ).all()
            return [
                IncidentEvent(
                    event_id=item.event_id,
                    event_type=item.event_type,
                    source=item.source,
                    signature_id=item.signature_id,
                    severity=item.severity,
                    cause_rank=item.cause_rank,
                    created_at=_aware(item.created_at),
                )
                for item in rows
            ]

        return self._run(action)