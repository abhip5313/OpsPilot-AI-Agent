"""Execution database (SQLAlchemy). SQLite file now; the same code runs on PostgreSQL later.

Every attempt is kept, also a refused one, with the person who asked, the Deployment as it was before and the result.
Each record is saved together with its audit record (table audit_log) in the SAME transaction. Records are only added and
read. Free text is redacted before it is saved.
"""

import re
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, TypeVar

from sqlalchemy import JSON, DateTime, Integer, String, Text, create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.audit.store import add_audit_row
from app.audit.store import Base as AuditBase
from app.core.audit import audit_event
from app.core.exceptions import ExecutionStoreError
from app.core.redact import redact_secrets, redact_tree
from app.remediation.models import Execution, ExecutionPage, NewExecution

T = TypeVar("T")

MAX_PAGE = 100
_ALLOWED_URL = re.compile(r"^(sqlite://|sqlite:///\S+|postgresql\+psycopg://\S+)$")


class ExecutionStore(Protocol):
    """What the rest of OpsPilot may ask of the executions."""

    def record(self, data: NewExecution) -> Execution: ...

    def get(self, execution_id: str) -> Execution | None: ...

    def list_executions(
        self,
        approval_id: str | None = None,
        incident_id: str | None = None,
        application_id: str | None = None,
        status: str | None = None,
        mode: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ExecutionPage: ...

    def last_success_at(self, cluster_id: str, namespace: str, deployment: str) -> datetime | None: ...

    def close(self) -> None: ...


class Base(DeclarativeBase):
    pass


class ExecutionRow(Base):
    """Table executions. seq gives a reliable order (newest = highest)."""

    __tablename__ = "executions"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    mode: Mapped[str] = mapped_column(String(8), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    message: Mapped[str] = mapped_column(Text)
    approval_id: Mapped[str] = mapped_column(String(36), index=True)
    incident_id: Mapped[str] = mapped_column(String(36), index=True)
    application_id: Mapped[str] = mapped_column(String(64), index=True)
    cluster_id: Mapped[str] = mapped_column(String(64))
    namespace: Mapped[str] = mapped_column(String(63))
    action_type: Mapped[str] = mapped_column(String(32))
    deployment: Mapped[str] = mapped_column(String(63))
    executed_by: Mapped[str] = mapped_column(String(60))
    restarted_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


def _aware(value: datetime) -> datetime:
    """SQLite returns time stamps without a time zone; everything is stored as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _to_execution(row: ExecutionRow) -> Execution:
    return Execution(
        id=row.id,
        mode=row.mode,
        status=row.status,
        code=row.code,
        message=row.message,
        approval_id=row.approval_id,
        incident_id=row.incident_id,
        application_id=row.application_id,
        cluster_id=row.cluster_id,
        namespace=row.namespace,
        action_type=row.action_type,
        deployment=row.deployment,
        executed_by=row.executed_by,
        restarted_at=row.restarted_at,
        before=dict(row.before) if row.before is not None else None,
        started_at=_aware(row.started_at),
        finished_at=_aware(row.finished_at),
    )


class SqlExecutionStore:
    """ExecutionStore on a SQLAlchemy database."""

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
            raise ExecutionStoreError("Execution database operation failed") from exc

    def close(self) -> None:
        """Release the database connections."""
        self._engine.dispose()

    def record(self, data: NewExecution) -> Execution:
        """Keep one attempt together with its audit record."""
        message = redact_secrets(data.message)[:500]

        def action(session: Session) -> Execution:
            row = ExecutionRow(
                id=str(uuid.uuid4()),
                started_at=data.started_at,
                finished_at=data.finished_at,
                mode=data.mode,
                status=data.status,
                code=data.code,
                message=message,
                approval_id=data.approval_id,
                incident_id=data.incident_id,
                application_id=data.application_id,
                cluster_id=data.cluster_id,
                namespace=data.namespace,
                action_type=data.action_type,
                deployment=data.deployment,
                executed_by=data.executed_by,
                restarted_at=data.restarted_at,
                before=redact_tree(data.before) if data.before is not None else None,
            )
            session.add(row)
            session.flush()
            add_audit_row(
                session,
                f"execution_{row.status}",
                {
                    "execution_id": row.id,
                    "approval_id": row.approval_id,
                    "mode": row.mode,
                    "status": row.status,
                    "code": row.code,
                    "message": row.message,
                    "cluster_id": row.cluster_id,
                    "namespace": row.namespace,
                    "action_type": row.action_type,
                    "deployment": row.deployment,
                    "restarted_at": row.restarted_at,
                },
                incident_id=row.incident_id,
                application_id=row.application_id,
                actor=row.executed_by,
                created_at=row.finished_at,
            )
            return _to_execution(row)

        execution = self._run(action)
        audit_event(
            f"execution_{execution.status}",
            execution_id=execution.id,
            approval_id=execution.approval_id,
            incident_id=execution.incident_id,
            application_id=execution.application_id,
            deployment=execution.deployment,
            mode=execution.mode,
            code=execution.code,
            executed_by=execution.executed_by,
        )
        return execution

    def get(self, execution_id: str) -> Execution | None:
        def action(session: Session) -> Execution | None:
            row = session.scalars(select(ExecutionRow).where(ExecutionRow.id == execution_id)).first()
            return _to_execution(row) if row is not None else None

        return self._run(action)

    def list_executions(
        self,
        approval_id: str | None = None,
        incident_id: str | None = None,
        application_id: str | None = None,
        status: str | None = None,
        mode: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ExecutionPage:
        """Attempts, newest first. Raises ValueError for a limit outside 1 to 100 or a negative offset."""
        if not 1 <= limit <= MAX_PAGE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise ValueError("offset must not be negative")

        def action(session: Session) -> ExecutionPage:
            rows_query = select(ExecutionRow)
            count_query = select(func.count()).select_from(ExecutionRow)
            for column, value in (
                (ExecutionRow.approval_id, approval_id),
                (ExecutionRow.incident_id, incident_id),
                (ExecutionRow.application_id, application_id),
                (ExecutionRow.status, status),
                (ExecutionRow.mode, mode),
            ):
                if value is not None:
                    rows_query = rows_query.where(column == value)
                    count_query = count_query.where(column == value)
            total = session.scalar(count_query) or 0
            rows = session.scalars(rows_query.order_by(ExecutionRow.seq.desc()).limit(limit).offset(offset)).all()
            items = [_to_execution(row) for row in rows]
            return ExecutionPage(total=total, count=len(items), items=items)

        return self._run(action)

    def last_success_at(self, cluster_id: str, namespace: str, deployment: str) -> datetime | None:
        """When this Deployment was last restarted for real (used for the cooldown)."""

        def action(session: Session) -> datetime | None:
            latest = session.scalar(
                select(func.max(ExecutionRow.finished_at)).where(
                    ExecutionRow.cluster_id == cluster_id,
                    ExecutionRow.namespace == namespace,
                    ExecutionRow.deployment == deployment,
                    ExecutionRow.mode == "execute",
                    ExecutionRow.status == "succeeded",
                )
            )
            return _aware(latest) if latest is not None else None

        return self._run(action)