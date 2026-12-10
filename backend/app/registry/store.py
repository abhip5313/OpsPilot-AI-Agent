"""Application registry database (SQLAlchemy). SQLite file now; the same code runs on PostgreSQL later.

Two tables: clusters and applications, in the same database as the incident history. There is no delete:
an application that is no longer watched is set inactive and its history stays. The database is opened on
first use, so the API starts even if the file is not reachable; every database failure becomes
RegistryStoreError. A rule that the caller broke (unknown cluster, id already used) is a ValueError with a
message that is safe to show.
"""

import re
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, TypeVar

from sqlalchemy import Boolean, DateTime, String, case, create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.exceptions import RegistryStoreError
from app.registry.models import (
    Application,
    ApplicationCreate,
    ApplicationPage,
    ApplicationUpdate,
    Cluster,
    ClusterCreate,
)
from app.registry.seed import DEMO_APPLICATIONS, DEMO_CLUSTER

T = TypeVar("T")

MAX_PAGE = 100
MAX_CLUSTERS = 100
_ALLOWED_URL = re.compile(r"^(sqlite://|sqlite:///\S+|postgresql\+psycopg://\S+)$")


class RegistryConflictError(ValueError):
    """The id is already used (the message is safe to show)."""


class RegistryRuleError(ValueError):
    """The request breaks a registry rule, for example an unknown cluster (the message is safe to show)."""


class RegistryStore(Protocol):
    """What the rest of OpsPilot may ask of the registry."""

    def create_cluster(self, data: ClusterCreate) -> Cluster: ...

    def get_cluster(self, cluster_id: str) -> Cluster | None: ...

    def list_clusters(self) -> list[Cluster]: ...

    def create_application(self, data: ApplicationCreate) -> Application: ...

    def get_application(self, application_id: str) -> Application | None: ...

    def list_applications(
        self,
        environment: str | None = None,
        cluster_id: str | None = None,
        active_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> ApplicationPage: ...

    def update_application(self, application_id: str, data: ApplicationUpdate) -> Application | None: ...

    def find_by_repository(self, repository: str) -> list[Application]: ...

    def count_applications(self) -> tuple[int, int]: ...

    def count_clusters(self) -> int: ...

    def close(self) -> None: ...


class Base(DeclarativeBase):
    pass


class ClusterRow(Base):
    """Table clusters."""

    __tablename__ = "clusters"

    id: Mapped[str] = mapped_column(String(41), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(16))
    description: Mapped[str] = mapped_column(String(300))
    credentials_ref: Mapped[str | None] = mapped_column(String(41), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ApplicationRow(Base):
    """Table applications. cluster_id is checked by the store (SQLite does not enforce foreign keys)."""

    __tablename__ = "applications"

    id: Mapped[str] = mapped_column(String(41), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    environment: Mapped[str] = mapped_column(String(16), index=True)
    cluster_id: Mapped[str] = mapped_column(String(41), index=True)
    namespace: Mapped[str] = mapped_column(String(63))
    repository: Mapped[str | None] = mapped_column(String(201), nullable=True, index=True)
    runtime: Mapped[str | None] = mapped_column(String(80), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _aware(value: datetime) -> datetime:
    """SQLite returns time stamps without a time zone; everything is stored as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _to_cluster(row: ClusterRow) -> Cluster:
    return Cluster(
        id=row.id,
        name=row.name,
        kind=row.kind,
        description=row.description,
        credentials_ref=row.credentials_ref,
        created_at=_aware(row.created_at),
    )


def _to_application(row: ApplicationRow) -> Application:
    return Application(
        id=row.id,
        name=row.name,
        environment=row.environment,
        cluster_id=row.cluster_id,
        namespace=row.namespace,
        repository=row.repository,
        runtime=row.runtime,
        active=row.active,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _new_cluster_row(data: ClusterCreate, now: datetime) -> ClusterRow:
    return ClusterRow(
        id=data.id,
        name=data.name,
        kind=data.kind,
        description=data.description,
        credentials_ref=data.credentials_ref,
        created_at=now,
    )


def _new_application_row(data: ApplicationCreate, now: datetime) -> ApplicationRow:
    return ApplicationRow(
        id=data.id,
        name=data.name,
        environment=data.environment,
        cluster_id=data.cluster_id,
        namespace=data.namespace,
        repository=data.repository,
        runtime=data.runtime,
        active=True,
        created_at=now,
        updated_at=now,
    )


def _flush(session: Session, conflict_message: str) -> None:
    """Write now, so that a duplicate id (also one added by another process a moment ago) shows up here."""
    try:
        session.flush()
    except IntegrityError as exc:
        raise RegistryConflictError(conflict_message) from exc


class SqlRegistryStore:
    """RegistryStore on a SQLAlchemy database (the same DATABASE_URL as the incident history)."""

    def __init__(self, database_url: str, seed_demo: bool = False) -> None:
        """Raises ValueError for an unsupported URL. No connection is made here.

        seed_demo adds the demo cluster and the two demo applications on first use if they are missing.
        """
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
        self._seed_demo = seed_demo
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
            if self._seed_demo:
                self._seed()
            self._ready = True

    def _seed(self) -> None:
        now = datetime.now(timezone.utc)
        try:
            with self._sessions.begin() as session:
                if session.get(ClusterRow, DEMO_CLUSTER.id) is None:
                    session.add(_new_cluster_row(DEMO_CLUSTER, now))
                for demo in DEMO_APPLICATIONS:
                    if session.get(ApplicationRow, demo.id) is None:
                        session.add(_new_application_row(demo, now))
        except IntegrityError:
            pass  # another process (API and collector start together) added the same rows a moment ago

    def _run(self, action: Callable[[Session], T]) -> T:
        try:
            self._ensure_ready()
            with self._sessions.begin() as session:  # commits on success, rolls back on any error
                return action(session)
        except (SQLAlchemyError, OSError) as exc:
            raise RegistryStoreError("Registry database operation failed") from exc

    # ---- clusters ----

    def create_cluster(self, data: ClusterCreate) -> Cluster:
        """Raises RegistryConflictError if the id is already used."""
        now = datetime.now(timezone.utc)

        def action(session: Session) -> Cluster:
            if session.get(ClusterRow, data.id) is not None:
                raise RegistryConflictError(f"cluster '{data.id}' already exists")
            row = _new_cluster_row(data, now)
            session.add(row)
            _flush(session, f"cluster '{data.id}' already exists")
            return _to_cluster(row)

        return self._run(action)

    def get_cluster(self, cluster_id: str) -> Cluster | None:
        def action(session: Session) -> Cluster | None:
            row = session.get(ClusterRow, cluster_id)
            return _to_cluster(row) if row is not None else None

        return self._run(action)

    def list_clusters(self) -> list[Cluster]:
        """All clusters ordered by id (at most 100)."""

        def action(session: Session) -> list[Cluster]:
            rows = session.scalars(select(ClusterRow).order_by(ClusterRow.id).limit(MAX_CLUSTERS)).all()
            return [_to_cluster(row) for row in rows]

        return self._run(action)

    # ---- applications ----

    def create_application(self, data: ApplicationCreate) -> Application:
        """Register an application.

        Raises:
            RegistryRuleError: the cluster is not registered.
            RegistryConflictError: the application id is already used.
        """
        now = datetime.now(timezone.utc)

        def action(session: Session) -> Application:
            if session.get(ClusterRow, data.cluster_id) is None:
                raise RegistryRuleError(f"cluster '{data.cluster_id}' is not registered")
            if session.get(ApplicationRow, data.id) is not None:
                raise RegistryConflictError(f"application '{data.id}' already exists")
            row = _new_application_row(data, now)
            session.add(row)
            _flush(session, f"application '{data.id}' already exists")
            return _to_application(row)

        return self._run(action)

    def get_application(self, application_id: str) -> Application | None:
        def action(session: Session) -> Application | None:
            row = session.get(ApplicationRow, application_id)
            return _to_application(row) if row is not None else None

        return self._run(action)

    def list_applications(
        self,
        environment: str | None = None,
        cluster_id: str | None = None,
        active_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> ApplicationPage:
        """Applications ordered by id. Raises ValueError for a limit outside 1 to 100 or a negative offset."""
        if not 1 <= limit <= MAX_PAGE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise ValueError("offset must not be negative")

        def action(session: Session) -> ApplicationPage:
            rows_query = select(ApplicationRow)
            count_query = select(func.count()).select_from(ApplicationRow)
            if environment is not None:
                rows_query = rows_query.where(ApplicationRow.environment == environment)
                count_query = count_query.where(ApplicationRow.environment == environment)
            if cluster_id is not None:
                rows_query = rows_query.where(ApplicationRow.cluster_id == cluster_id)
                count_query = count_query.where(ApplicationRow.cluster_id == cluster_id)
            if active_only:
                rows_query = rows_query.where(ApplicationRow.active.is_(True))
                count_query = count_query.where(ApplicationRow.active.is_(True))
            total = session.scalar(count_query) or 0
            rows = session.scalars(rows_query.order_by(ApplicationRow.id).limit(limit).offset(offset)).all()
            items = [_to_application(row) for row in rows]
            return ApplicationPage(total=total, count=len(items), items=items)

        return self._run(action)

    def update_application(self, application_id: str, data: ApplicationUpdate) -> Application | None:
        """Change the fields that were sent. Returns None if the application does not exist.

        Raises:
            RegistryRuleError: the new cluster is not registered.
        """

        def action(session: Session) -> Application | None:
            row = session.get(ApplicationRow, application_id)
            if row is None:
                return None
            changes = {name: getattr(data, name) for name in data.model_fields_set}
            new_cluster = changes.get("cluster_id")
            if new_cluster is not None and session.get(ClusterRow, new_cluster) is None:
                raise RegistryRuleError(f"cluster '{new_cluster}' is not registered")
            for name, value in changes.items():
                setattr(row, name, value)
            row.updated_at = datetime.now(timezone.utc)
            session.flush()
            return _to_application(row)

        return self._run(action)

    def find_by_repository(self, repository: str) -> list[Application]:
        """Active applications of a GitHub repository (owner/name, case does not matter), ordered by id.

        Several applications can share a repository (for example staging and production), so this is a list.
        """
        wanted = repository.strip().lower()

        def action(session: Session) -> list[Application]:
            rows = session.scalars(
                select(ApplicationRow)
                .where(func.lower(ApplicationRow.repository) == wanted, ApplicationRow.active.is_(True))
                .order_by(ApplicationRow.id)
            ).all()
            return [_to_application(row) for row in rows]

        return self._run(action)

    def count_applications(self) -> tuple[int, int]:
        """(all applications, active applications) in ONE query (the overview uses it)."""

        def action(session: Session) -> tuple[int, int]:
            query = select(
                func.count(), func.coalesce(func.sum(case((ApplicationRow.active.is_(True), 1), else_=0)), 0)
            ).select_from(ApplicationRow)
            total, active = session.execute(query).one()
            return int(total), int(active)

        return self._run(action)

    def count_clusters(self) -> int:
        """How many clusters are registered, in ONE query (the overview uses it)."""

        def action(session: Session) -> int:
            return int(session.scalar(select(func.count()).select_from(ClusterRow)) or 0)

        return self._run(action)

    def close(self) -> None:
        """Release the database connections."""
        self._engine.dispose()