"""Verification database (SQLAlchemy). SQLite file now; the same code runs on PostgreSQL later.

Every verification is kept with the person who asked and what the cluster looked like. Each record is saved together
with its audit record (table audit_log) in the SAME transaction. Records are only added and read.
"""

import re
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, TypeVar

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text, create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.audit.store import add_audit_row
from app.audit.store import Base as AuditBase
from app.core.audit import audit_event
from app.core.exceptions import VerificationStoreError
from app.core.redact import redact_secrets, redact_tree
from app.verification.models import NewVerification, Verification, VerificationPage

T = TypeVar("T")

MAX_PAGE = 100
_ALLOWED_URL = re.compile(r"^(sqlite://|sqlite:///\S+|postgresql\+psycopg://\S+)$")


class VerificationStore(Protocol):
    """What the rest of OpsPilot may ask of the verifications."""

    def record(self, data: NewVerification) -> Verification: ...

    def get(self, verification_id: str) -> Verification | None: ...

    def list_verifications(
        self,
        execution_id: str | None = None,
        incident_id: str | None = None,
        application_id: str | None = None,
        verdict: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> VerificationPage: ...

    def close(self) -> None: ...


class Base(DeclarativeBase):
    pass


class VerificationRow(Base):
    """Table verifications. seq gives a reliable order (newest = highest)."""

    __tablename__ = "verifications"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    execution_id: Mapped[str] = mapped_column(String(36), index=True)
    approval_id: Mapped[str] = mapped_column(String(36), index=True)
    incident_id: Mapped[str] = mapped_column(String(36), index=True)
    application_id: Mapped[str] = mapped_column(String(64), index=True)
    cluster_id: Mapped[str] = mapped_column(String(64))
    namespace: Mapped[str] = mapped_column(String(63))
    deployment: Mapped[str] = mapped_column(String(63))
    verified_by: Mapped[str] = mapped_column(String(60))
    verdict: Mapped[str] = mapped_column(String(16), index=True)
    message: Mapped[str] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer)
    incident_resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    observation: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


def _aware(value: datetime) -> datetime:
    """SQLite returns time stamps without a time zone; everything is stored as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _to_verification(row: VerificationRow) -> Verification:
    return Verification(
        id=row.id,
        execution_id=row.execution_id,
        approval_id=row.approval_id,
        incident_id=row.incident_id,
        application_id=row.application_id,
        cluster_id=row.cluster_id,
        namespace=row.namespace,
        deployment=row.deployment,
        verified_by=row.verified_by,
        verdict=row.verdict,
        message=row.message,
        attempts=row.attempts,
        incident_resolved=bool(row.incident_resolved),
        observation=dict(row.observation) if row.observation is not None else None,
        started_at=_aware(row.started_at),
        finished_at=_aware(row.finished_at),
    )


class SqlVerificationStore:
    """VerificationStore on a SQLAlchemy database."""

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
            AuditBase.metadata.create_all(self._engine)  # the audit table is written in the same transaction
            self._ready = True

    def _run(self, action: Callable[[Session], T]) -> T:
        try:
            self._ensure_ready()
            with self._sessions.begin() as session:  # commits on success, rolls back on any error
                return action(session)
        except (SQLAlchemyError, OSError) as exc:
            raise VerificationStoreError("Verification database operation failed") from exc

    def close(self) -> None:
        """Release the database connections."""
        self._engine.dispose()

    def record(self, data: NewVerification) -> Verification:
        """Keep one verification together with its audit record."""
        message = redact_secrets(data.message)[:500]

        def action(session: Session) -> Verification:
            row = VerificationRow(
                id=str(uuid.uuid4()),
                started_at=data.started_at,
                finished_at=data.finished_at,
                execution_id=data.execution_id,
                approval_id=data.approval_id,
                incident_id=data.incident_id,
                application_id=data.application_id,
                cluster_id=data.cluster_id,
                namespace=data.namespace,
                deployment=data.deployment,
                verified_by=data.verified_by,
                verdict=data.verdict,
                message=message,
                attempts=data.attempts,
                incident_resolved=data.incident_resolved,
                observation=redact_tree(data.observation) if data.observation is not None else None,
            )
            session.add(row)
            session.flush()
            add_audit_row(
                session,
                f"verification_{row.verdict}",
                {
                    "verification_id": row.id,
                    "execution_id": row.execution_id,
                    "approval_id": row.approval_id,
                    "verdict": row.verdict,
                    "message": row.message,
                    "attempts": row.attempts,
                    "incident_resolved": row.incident_resolved,
                    "cluster_id": row.cluster_id,
                    "namespace": row.namespace,
                    "deployment": row.deployment,
                },
                incident_id=row.incident_id,
                application_id=row.application_id,
                actor=row.verified_by,
                created_at=row.finished_at,
            )
            return _to_verification(row)

        verification = self._run(action)
        audit_event(
            f"verification_{verification.verdict}",
            verification_id=verification.id,
            execution_id=verification.execution_id,
            incident_id=verification.incident_id,
            application_id=verification.application_id,
            deployment=verification.deployment,
            incident_resolved=verification.incident_resolved,
            verified_by=verification.verified_by,
        )
        return verification

    def get(self, verification_id: str) -> Verification | None:
        def action(session: Session) -> Verification | None:
            row = session.scalars(select(VerificationRow).where(VerificationRow.id == verification_id)).first()
            return _to_verification(row) if row is not None else None

        return self._run(action)

    def list_verifications(
        self,
        execution_id: str | None = None,
        incident_id: str | None = None,
        application_id: str | None = None,
        verdict: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> VerificationPage:
        """Verifications, newest first. Raises ValueError for a limit outside 1 to 100 or a negative offset."""
        if not 1 <= limit <= MAX_PAGE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise ValueError("offset must not be negative")

        def action(session: Session) -> VerificationPage:
            rows_query = select(VerificationRow)
            count_query = select(func.count()).select_from(VerificationRow)
            for column, value in (
                (VerificationRow.execution_id, execution_id),
                (VerificationRow.incident_id, incident_id),
                (VerificationRow.application_id, application_id),
                (VerificationRow.verdict, verdict),
            ):
                if value is not None:
                    rows_query = rows_query.where(column == value)
                    count_query = count_query.where(column == value)
            total = session.scalar(count_query) or 0
            rows = session.scalars(rows_query.order_by(VerificationRow.seq.desc()).limit(limit).offset(offset)).all()
            items = [_to_verification(row) for row in rows]
            return VerificationPage(total=total, count=len(items), items=items)

        return self._run(action)