"""Audit log database (SQLAlchemy). SQLite file now; the same code runs on PostgreSQL later.

Records are only added and read: this code has no update and no delete. (The database itself does not forbid it:
protect the database file or user in production.) Every value is redacted and the size is limited before a record is
kept. The database is opened on first use; every database failure becomes AuditStoreError.
"""

import json
import re
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, TypeVar

from sqlalchemy import JSON, DateTime, Integer, String, create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.audit.models import AuditEntry, AuditPage
from app.core.exceptions import AuditStoreError
from app.core.redact import redact_tree

T = TypeVar("T")

MAX_PAGE = 200
MAX_DETAILS_CHARS = 4000
_ALLOWED_URL = re.compile(r"^(sqlite://|sqlite:///\S+|postgresql\+psycopg://\S+)$")


class AuditStore(Protocol):
    """What the rest of OpsPilot may ask of the audit log."""

    def record(
        self,
        event: str,
        details: dict[str, Any],
        incident_id: str | None = None,
        application_id: str | None = None,
        actor: str | None = None,
    ) -> None: ...

    def list_events(
        self,
        event: str | None = None,
        incident_id: str | None = None,
        application_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AuditPage: ...

    def close(self) -> None: ...


class Base(DeclarativeBase):
    pass


class AuditRow(Base):
    """Table audit_log. seq gives a reliable order (newest = highest)."""

    __tablename__ = "audit_log"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    event: Mapped[str] = mapped_column(String(64), index=True)
    incident_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    application_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    actor: Mapped[str | None] = mapped_column(String(60), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON)


def _aware(value: datetime) -> datetime:
    """SQLite returns time stamps without a time zone; everything is stored as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def safe_details(details: dict[str, Any]) -> dict[str, Any]:
    """The values of an event as plain JSON, redacted, and not larger than MAX_DETAILS_CHARS."""
    clean = redact_tree(details)
    text = json.dumps(clean, default=str)
    if len(text) > MAX_DETAILS_CHARS:
        return {"truncated": True, "keys": sorted(str(key) for key in clean)[:30]}
    loaded = json.loads(text)
    return loaded if isinstance(loaded, dict) else {}


def add_audit_row(
    session: Session,
    event: str,
    details: dict[str, Any],
    *,
    incident_id: str | None = None,
    application_id: str | None = None,
    actor: str | None = None,
    created_at: datetime | None = None,
) -> None:
    """Add one record in the given session (so it is saved in the same transaction as the change it describes)."""
    session.add(
        AuditRow(
            created_at=created_at or datetime.now(timezone.utc),
            event=str(event)[:64],
            incident_id=incident_id if isinstance(incident_id, str) and len(incident_id) == 36 else None,
            application_id=application_id[:64] if isinstance(application_id, str) and application_id else None,
            actor=actor[:60] if isinstance(actor, str) and actor else None,
            details=safe_details(details),
        )
    )


def _to_entry(row: AuditRow) -> AuditEntry:
    return AuditEntry(
        id=row.seq,
        created_at=_aware(row.created_at),
        event=row.event,
        incident_id=row.incident_id,
        application_id=row.application_id,
        actor=row.actor,
        details=dict(row.details or {}),
    )


class SqlAuditStore:
    """AuditStore on a SQLAlchemy database."""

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
            raise AuditStoreError("Audit database operation failed") from exc

    def close(self) -> None:
        """Release the database connections."""
        self._engine.dispose()

    def record(
        self,
        event: str,
        details: dict[str, Any],
        incident_id: str | None = None,
        application_id: str | None = None,
        actor: str | None = None,
    ) -> None:
        """Keep one record."""

        def action(session: Session) -> None:
            add_audit_row(session, event, details, incident_id=incident_id, application_id=application_id, actor=actor)

        self._run(action)

    def list_events(
        self,
        event: str | None = None,
        incident_id: str | None = None,
        application_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AuditPage:
        """Records, newest first. Raises ValueError for a limit outside 1 to 200 or a negative offset."""
        if not 1 <= limit <= MAX_PAGE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise ValueError("offset must not be negative")

        def action(session: Session) -> AuditPage:
            rows_query = select(AuditRow)
            count_query = select(func.count()).select_from(AuditRow)
            for column, value in (
                (AuditRow.event, event),
                (AuditRow.incident_id, incident_id),
                (AuditRow.application_id, application_id),
            ):
                if value is not None:
                    rows_query = rows_query.where(column == value)
                    count_query = count_query.where(column == value)
            total = session.scalar(count_query) or 0
            rows = session.scalars(rows_query.order_by(AuditRow.seq.desc()).limit(limit).offset(offset)).all()
            items = [_to_entry(row) for row in rows]
            return AuditPage(total=total, count=len(items), items=items)

        return self._run(action)