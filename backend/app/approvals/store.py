"""Approval database (SQLAlchemy). SQLite file now; the same code runs on PostgreSQL later.

Every change of an approval (request, decision, refused decision, use) is written to the audit log (table
audit_log) in the SAME transaction: there is no decision without its audit record. A decision is a single
conditional UPDATE (only while the request is pending and not expired), so two people cannot both decide the same
request. An approval is single-use: mark_used() succeeds once. Free text is redacted before it is saved.
"""

import re
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol, TypeVar

from sqlalchemy import DateTime, Integer, String, Text, and_, create_engine, func, or_, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.approvals.models import (
    Approval,
    ApprovalPage,
    ApprovalStatus,
    CreateOutcome,
    DecisionOutcome,
    NewApproval,
)
from app.audit.store import AuditRow, add_audit_row
from app.audit.store import Base as AuditBase
from app.core.audit import audit_event
from app.core.exceptions import ApprovalStoreError
from app.core.redact import redact_secrets

T = TypeVar("T")

MAX_PAGE = 100
_ALLOWED_URL = re.compile(r"^(sqlite://|sqlite:///\S+|postgresql\+psycopg://\S+)$")

Clock = Callable[[], datetime]

__all__ = ["ApprovalStore", "SqlApprovalStore", "AuditRow"]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ApprovalStore(Protocol):
    """What the rest of OpsPilot may ask of the approvals."""

    def create(self, data: NewApproval) -> CreateOutcome: ...

    def get(self, approval_id: str) -> Approval | None: ...

    def list_approvals(
        self,
        status: ApprovalStatus | None = None,
        incident_id: str | None = None,
        application_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ApprovalPage: ...

    def count_pending(self) -> int: ...

    def decide(self, approval_id: str, approve: bool, decided_by: str, comment: str | None) -> DecisionOutcome: ...

    def mark_used(self, approval_id: str) -> bool: ...

    def close(self) -> None: ...


class Base(DeclarativeBase):
    pass


class ApprovalRow(Base):
    """Table approvals. status is pending, approved or rejected; expired and used are worked out (see _effective_status)."""

    __tablename__ = "approvals"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    incident_id: Mapped[str] = mapped_column(String(36), index=True)
    analysis_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    root_cause_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    application_id: Mapped[str] = mapped_column(String(64), index=True)
    environment: Mapped[str] = mapped_column(String(16))
    cluster_id: Mapped[str] = mapped_column(String(64))
    namespace: Mapped[str] = mapped_column(String(63))
    action_type: Mapped[str] = mapped_column(String(32))
    deployment: Mapped[str] = mapped_column(String(63))
    reason: Mapped[str] = mapped_column(Text)
    requested_by: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(16), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(60), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


def _aware(value: datetime) -> datetime:
    """SQLite returns time stamps without a time zone; everything is stored as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _optional_aware(value: datetime | None) -> datetime | None:
    return _aware(value) if value is not None else None


def _effective_status(row: ApprovalRow, now: datetime) -> str:
    if row.status == "pending":
        return "expired" if _aware(row.expires_at) <= now else "pending"
    if row.status == "approved":
        if row.used_at is not None:
            return "used"
        if row.valid_until is not None and _aware(row.valid_until) <= now:
            return "expired"
        return "approved"
    return row.status


def _to_approval(row: ApprovalRow, now: datetime) -> Approval:
    return Approval(
        id=row.id,
        incident_id=row.incident_id,
        analysis_id=row.analysis_id,
        root_cause_id=row.root_cause_id,
        application_id=row.application_id,
        environment=row.environment,
        cluster_id=row.cluster_id,
        namespace=row.namespace,
        action_type=row.action_type,
        deployment=row.deployment,
        reason=row.reason,
        requested_by=row.requested_by,
        status=_effective_status(row, now),
        created_at=_aware(row.created_at),
        expires_at=_aware(row.expires_at),
        decided_by=row.decided_by,
        decided_at=_optional_aware(row.decided_at),
        decision_comment=row.decision_comment,
        valid_until=_optional_aware(row.valid_until),
        used_at=_optional_aware(row.used_at),
    )


def _details(row: ApprovalRow) -> dict[str, Any]:
    """The values of an approval that go into every audit record about it."""
    return {
        "approval_id": row.id,
        "incident_id": row.incident_id,
        "application_id": row.application_id,
        "environment": row.environment,
        "cluster_id": row.cluster_id,
        "namespace": row.namespace,
        "action_type": row.action_type,
        "deployment": row.deployment,
        "requested_by": row.requested_by,
    }


class SqlApprovalStore:
    """ApprovalStore on a SQLAlchemy database."""

    def __init__(
        self,
        database_url: str,
        ttl_seconds: int = 3600,
        valid_seconds: int = 1800,
        clock: Clock = _utc_now,
    ) -> None:
        """Raises ValueError for an unsupported URL. No connection is made here. clock is for tests."""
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
        self._ttl = timedelta(seconds=ttl_seconds)
        self._valid = timedelta(seconds=valid_seconds)
        self._clock = clock
        self._ready = False
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()

    # ---- internals ----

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
            raise ApprovalStoreError("Approval database operation failed") from exc

    def close(self) -> None:
        """Release the database connections."""
        self._engine.dispose()

    # ---- ApprovalStore ----

    def create(self, data: NewApproval) -> CreateOutcome:
        """Keep a new request. If the same request (incident, action, deployment) is already waiting, return that one."""
        now = self._clock()
        expires_at = now + self._ttl

        def action(session: Session) -> CreateOutcome:
            duplicate = session.scalars(
                select(ApprovalRow).where(
                    ApprovalRow.incident_id == data.incident_id,
                    ApprovalRow.action_type == data.action_type,
                    ApprovalRow.deployment == data.deployment,
                    ApprovalRow.status == "pending",
                    ApprovalRow.expires_at > now,
                )
            ).first()
            if duplicate is not None:
                return CreateOutcome("duplicate", _to_approval(duplicate, now))
            row = ApprovalRow(
                id=str(uuid.uuid4()),
                incident_id=data.incident_id,
                analysis_id=data.analysis_id,
                root_cause_id=data.root_cause_id,
                application_id=data.application_id,
                environment=data.environment,
                cluster_id=data.cluster_id,
                namespace=data.namespace,
                action_type=data.action_type,
                deployment=data.deployment,
                reason=redact_secrets(data.reason)[:500],
                requested_by=data.requested_by,
                status="pending",
                created_at=now,
                expires_at=expires_at,
            )
            session.add(row)
            session.flush()
            add_audit_row(
                session,
                "approval_requested",
                {**_details(row), "reason": row.reason, "expires_at": expires_at.isoformat()},
                incident_id=row.incident_id,
                application_id=row.application_id,
                actor=row.requested_by,
                created_at=now,
            )
            return CreateOutcome("created", _to_approval(row, now))

        with self._write_lock:
            outcome = self._run(action)
        if outcome.kind == "created":
            audit_event(
                "approval_requested",
                approval_id=outcome.approval.id,
                incident_id=outcome.approval.incident_id,
                application_id=outcome.approval.application_id,
                action_type=outcome.approval.action_type,
                deployment=outcome.approval.deployment,
                requested_by=outcome.approval.requested_by,
            )
        return outcome

    def get(self, approval_id: str) -> Approval | None:
        now = self._clock()

        def action(session: Session) -> Approval | None:
            row = session.scalars(select(ApprovalRow).where(ApprovalRow.id == approval_id)).first()
            return _to_approval(row, now) if row is not None else None

        return self._run(action)

    def list_approvals(
        self,
        status: ApprovalStatus | None = None,
        incident_id: str | None = None,
        application_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ApprovalPage:
        """Approvals, newest first. Raises ValueError for a limit outside 1 to 100 or a negative offset."""
        if not 1 <= limit <= MAX_PAGE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise ValueError("offset must not be negative")
        now = self._clock()

        def action(session: Session) -> ApprovalPage:
            conditions: list[Any] = []
            if status == "pending":
                conditions.append(and_(ApprovalRow.status == "pending", ApprovalRow.expires_at > now))
            elif status == "approved":
                conditions.append(
                    and_(ApprovalRow.status == "approved", ApprovalRow.used_at.is_(None), ApprovalRow.valid_until > now)
                )
            elif status == "rejected":
                conditions.append(ApprovalRow.status == "rejected")
            elif status == "used":
                conditions.append(and_(ApprovalRow.status == "approved", ApprovalRow.used_at.is_not(None)))
            elif status == "expired":
                conditions.append(
                    or_(
                        and_(ApprovalRow.status == "pending", ApprovalRow.expires_at <= now),
                        and_(
                            ApprovalRow.status == "approved",
                            ApprovalRow.used_at.is_(None),
                            ApprovalRow.valid_until <= now,
                        ),
                    )
                )
            if incident_id is not None:
                conditions.append(ApprovalRow.incident_id == incident_id)
            if application_id is not None:
                conditions.append(ApprovalRow.application_id == application_id)
            rows_query = select(ApprovalRow).where(*conditions)
            count_query = select(func.count()).select_from(ApprovalRow).where(*conditions)
            total = session.scalar(count_query) or 0
            rows = session.scalars(rows_query.order_by(ApprovalRow.seq.desc()).limit(limit).offset(offset)).all()
            items = [_to_approval(row, now) for row in rows]
            return ApprovalPage(total=total, count=len(items), items=items)

        return self._run(action)

    def count_pending(self) -> int:
        """Requests that wait for a decision and have not expired, in ONE count query (the overview uses it)."""
        now = self._clock()

        def action(session: Session) -> int:
            query = select(func.count()).select_from(ApprovalRow).where(ApprovalRow.status == "pending", ApprovalRow.expires_at > now)
            return int(session.scalar(query) or 0)

        return self._run(action)

    def decide(self, approval_id: str, approve: bool, decided_by: str, comment: str | None) -> DecisionOutcome:
        """Approve or reject a request that is still waiting. A refused attempt is audited too. Never raises for a refusal."""
        now = self._clock()
        attempted = "approve" if approve else "reject"
        clean_comment = redact_secrets(comment)[:500] if comment else None

        def refuse(session: Session, row: ApprovalRow | None, current: str) -> DecisionOutcome:
            add_audit_row(
                session,
                "approval_decision_refused",
                {
                    "approval_id": approval_id,
                    "attempted": attempted,
                    "current_status": current,
                    "decided_by": decided_by,
                },
                incident_id=row.incident_id if row is not None else None,
                application_id=row.application_id if row is not None else None,
                actor=decided_by,
                created_at=now,
            )
            if row is None:
                return DecisionOutcome("not_found", None)
            return DecisionOutcome("expired" if current == "expired" else "not_pending", _to_approval(row, now))

        def action(session: Session) -> DecisionOutcome:
            row = session.scalars(select(ApprovalRow).where(ApprovalRow.id == approval_id)).first()
            if row is None:
                return refuse(session, None, "not_found")
            current = _effective_status(row, now)
            if current != "pending":
                return refuse(session, row, current)
            new_status = "approved" if approve else "rejected"
            result = session.execute(
                update(ApprovalRow)
                .where(
                    ApprovalRow.id == approval_id,
                    ApprovalRow.status == "pending",
                    ApprovalRow.expires_at > now,
                )
                .values(
                    status=new_status,
                    decided_by=decided_by,
                    decided_at=now,
                    decision_comment=clean_comment,
                    valid_until=(now + self._valid) if approve else None,
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:  # type: ignore[attr-defined]  # someone else decided at the same moment
                session.refresh(row)
                return refuse(session, row, _effective_status(row, now))
            session.refresh(row)
            add_audit_row(
                session,
                f"approval_{new_status}",
                {
                    **_details(row),
                    "decided_by": decided_by,
                    "comment": clean_comment,
                    "valid_until": row.valid_until.isoformat() if row.valid_until is not None else None,
                },
                incident_id=row.incident_id,
                application_id=row.application_id,
                actor=decided_by,
                created_at=now,
            )
            return DecisionOutcome("decided", _to_approval(row, now))

        with self._write_lock:
            outcome = self._run(action)
        approval = outcome.approval
        if outcome.kind == "decided" and approval is not None:
            audit_event(
                f"approval_{approval.status}",
                approval_id=approval.id,
                incident_id=approval.incident_id,
                application_id=approval.application_id,
                action_type=approval.action_type,
                deployment=approval.deployment,
                decided_by=decided_by,
            )
        else:
            audit_event(
                "approval_decision_refused",
                approval_id=approval_id,
                attempted=attempted,
                outcome=outcome.kind,
                decided_by=decided_by,
            )
        return outcome

    def mark_used(self, approval_id: str) -> bool:
        """For the executor (Step 41): spend an approval. True only once, and only while it is approved and valid."""
        now = self._clock()

        def action(session: Session) -> bool:
            result = session.execute(
                update(ApprovalRow)
                .where(
                    ApprovalRow.id == approval_id,
                    ApprovalRow.status == "approved",
                    ApprovalRow.used_at.is_(None),
                    ApprovalRow.valid_until > now,
                )
                .values(used_at=now)
                .execution_options(synchronize_session=False)
            )
            used = result.rowcount == 1  # type: ignore[attr-defined]
            row = session.scalars(select(ApprovalRow).where(ApprovalRow.id == approval_id)).first()
            add_audit_row(
                session,
                "approval_used" if used else "approval_use_refused",
                {"approval_id": approval_id, **(_details(row) if row is not None else {})},
                incident_id=row.incident_id if row is not None else None,
                application_id=row.application_id if row is not None else None,
                created_at=now,
            )
            return used

        with self._write_lock:
            used = self._run(action)
        audit_event("approval_used" if used else "approval_use_refused", approval_id=approval_id)
        return used