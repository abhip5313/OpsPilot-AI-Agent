"""Alert database (SQLAlchemy). SQLite file now; the same code runs on PostgreSQL later.

One alert is kept per incident, kind and severity (a unique key), so a repeated event never raises the same alert
twice. Alerts are never deleted: they are acknowledged. Free text is redacted before it is saved. The database is
opened on first use; every database failure becomes AlertStoreError.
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

from app.alerts.models import Alert, AlertPage, AlertStatus, NewAlert
from app.core.exceptions import AlertStoreError
from app.core.redact import redact_secrets

T = TypeVar("T")

MAX_PAGE = 100
_ALLOWED_URL = re.compile(r"^(sqlite://|sqlite:///\S+|postgresql\+psycopg://\S+)$")


class AlertStore(Protocol):
    """What the rest of OpsPilot may ask of the alerts."""

    def save(self, data: NewAlert) -> Alert | None: ...

    def get(self, alert_id: str) -> Alert | None: ...

    def list_alerts(
        self,
        status: AlertStatus | None = None,
        severity: str | None = None,
        incident_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AlertPage: ...

    def count_by_severity(self, status: AlertStatus) -> dict[str, int]: ...

    def acknowledge(self, alert_id: str) -> Alert | None: ...

    def set_delivery(self, alert_id: str, delivery: dict[str, str]) -> None: ...

    def close(self) -> None: ...


class Base(DeclarativeBase):
    pass


class AlertRow(Base):
    """Table alerts. seq gives a reliable order (newest = highest)."""

    __tablename__ = "alerts"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    alert_key: Mapped[str] = mapped_column(String(100), unique=True)
    incident_id: Mapped[str] = mapped_column(String(36), index=True)
    application_id: Mapped[str] = mapped_column(String(64), index=True)
    environment: Mapped[str] = mapped_column(String(16))
    severity: Mapped[str] = mapped_column(String(16), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery: Mapped[dict[str, Any]] = mapped_column(JSON)


def _aware(value: datetime) -> datetime:
    """SQLite returns time stamps without a time zone; everything is stored as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _to_alert(row: AlertRow) -> Alert:
    return Alert(
        id=row.id,
        created_at=_aware(row.created_at),
        incident_id=row.incident_id,
        application_id=row.application_id,
        environment=row.environment,
        severity=row.severity,
        kind=row.kind,
        title=row.title,
        message=row.message,
        status=row.status,
        acknowledged_at=_aware(row.acknowledged_at) if row.acknowledged_at is not None else None,
        delivery={str(key): str(value) for key, value in (row.delivery or {}).items()},
    )


class SqlAlertStore:
    """AlertStore on a SQLAlchemy database."""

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
        self._save_lock = threading.Lock()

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
            raise AlertStoreError("Alert database operation failed") from exc

    def close(self) -> None:
        """Release the database connections."""
        self._engine.dispose()

    # ---- AlertStore ----

    def save(self, data: NewAlert) -> Alert | None:
        """Keep an alert. None if the same alert (incident, kind, severity) was kept before."""
        now = datetime.now(timezone.utc)
        key = f"{data.incident_id}:{data.kind}:{data.severity}"

        def action(session: Session) -> Alert | None:
            if session.scalars(select(AlertRow).where(AlertRow.alert_key == key)).first() is not None:
                return None
            row = AlertRow(
                id=str(uuid.uuid4()),
                alert_key=key,
                incident_id=data.incident_id,
                application_id=data.application_id,
                environment=data.environment,
                severity=data.severity,
                kind=data.kind,
                title=redact_secrets(data.title)[:200],
                message=redact_secrets(data.message)[:1000],
                status="new",
                created_at=now,
                acknowledged_at=None,
                delivery={},
            )
            session.add(row)
            session.flush()
            return _to_alert(row)

        with self._save_lock:
            return self._run(action)

    def get(self, alert_id: str) -> Alert | None:
        def action(session: Session) -> Alert | None:
            row = session.scalars(select(AlertRow).where(AlertRow.id == alert_id)).first()
            return _to_alert(row) if row is not None else None

        return self._run(action)

    def list_alerts(
        self,
        status: AlertStatus | None = None,
        severity: str | None = None,
        incident_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AlertPage:
        """Alerts, newest first. Raises ValueError for a limit outside 1 to 100 or a negative offset."""
        if not 1 <= limit <= MAX_PAGE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise ValueError("offset must not be negative")

        def action(session: Session) -> AlertPage:
            rows_query = select(AlertRow)
            count_query = select(func.count()).select_from(AlertRow)
            for column, value in (
                (AlertRow.status, status),
                (AlertRow.severity, severity),
                (AlertRow.incident_id, incident_id),
            ):
                if value is not None:
                    rows_query = rows_query.where(column == value)
                    count_query = count_query.where(column == value)
            total = session.scalar(count_query) or 0
            rows = session.scalars(rows_query.order_by(AlertRow.seq.desc()).limit(limit).offset(offset)).all()
            items = [_to_alert(row) for row in rows]
            return AlertPage(total=total, count=len(items), items=items)

        return self._run(action)

    def count_by_severity(self, status: AlertStatus) -> dict[str, int]:
        """How many alerts with this status there are for every severity, in ONE grouped query (the overview uses it)."""

        def action(session: Session) -> dict[str, int]:
            rows = session.execute(
                select(AlertRow.severity, func.count()).where(AlertRow.status == status).group_by(AlertRow.severity)
            ).all()
            return {severity: int(count) for severity, count in rows}

        return self._run(action)

    def acknowledge(self, alert_id: str) -> Alert | None:
        """Mark an alert as seen. Doing it again changes nothing. None if the alert does not exist."""
        now = datetime.now(timezone.utc)

        def action(session: Session) -> Alert | None:
            row = session.scalars(select(AlertRow).where(AlertRow.id == alert_id)).first()
            if row is None:
                return None
            if row.status != "acknowledged":
                row.status = "acknowledged"
                row.acknowledged_at = now
                session.flush()
            return _to_alert(row)

        return self._run(action)

    def set_delivery(self, alert_id: str, delivery: dict[str, str]) -> None:
        """Keep, per channel, whether the alert was sent."""

        def action(session: Session) -> None:
            row = session.scalars(select(AlertRow).where(AlertRow.id == alert_id)).first()
            if row is not None:
                row.delivery = dict(delivery)  # a new dict, so the JSON change is saved

        self._run(action)