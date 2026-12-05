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
from datetime import datetime, timezone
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
    SimilarIncident,
)

T = TypeVar("T")

MAX_PAGE = 100
MAX_SIMILAR = 10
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

    def update(self, incident_id: str, data: IncidentUpdate) -> Incident | None: ...

    def find_similar(
        self,
        signature_ids: Sequence[str],
        application_id: str | None = None,
        environment: str | None = None,
        limit: int = 5,
        exclude_id: str | None = None,
    ) -> list[SimilarIncident]: ...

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