"""User database (SQLAlchemy). SQLite file now; the same code runs on PostgreSQL later.

Only the password HASH is stored. The last active administrator can neither be disabled nor lowered (checked inside
the same transaction), so the system cannot lock itself out. Every database failure becomes AuthStoreError.
"""

import re
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, TypeVar

from sqlalchemy import Boolean, DateTime, String, create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.models import Role, User
from app.core.exceptions import AuthStoreError

T = TypeVar("T")
_ALLOWED_URL = re.compile(r"^(sqlite://|sqlite:///\S+|postgresql\+psycopg://\S+)$")
MAX_USERS = 1000


class UserExistsError(Exception):
    """The user name is taken."""


class LastAdminError(Exception):
    """The change would leave no active administrator."""


@dataclass(frozen=True)
class UserRecord:
    """A user with the password hash. Only the login code sees this; the API shows User."""

    user: User
    password_hash: str


class UserStore(Protocol):
    def count(self) -> int: ...

    def create(self, username: str, password_hash: str, role: Role) -> User: ...

    def get_record(self, username: str) -> UserRecord | None: ...

    def get_by_id(self, user_id: str) -> User | None: ...

    def list_users(self) -> list[User]: ...

    def update(
        self, username: str, role: Role | None = None, disabled: bool | None = None, password_hash: str | None = None
    ) -> User | None: ...

    def touch_login(self, user_id: str) -> None: ...

    def close(self) -> None: ...


class Base(DeclarativeBase):
    pass


class UserRow(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    username: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(16))
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _to_user(row: UserRow) -> User:
    return User(
        id=row.id,
        username=row.username,
        role=Role(row.role),
        disabled=bool(row.disabled),
        created_at=_aware(row.created_at),
        last_login_at=_aware(row.last_login_at) if row.last_login_at else None,
    )


def _active_admins(session: Session) -> int:
    return int(
        session.scalar(
            select(func.count()).select_from(UserRow).where(UserRow.role == Role.ADMIN.value, UserRow.disabled.is_(False))
        )
        or 0
    )


class SqlUserStore:
    """UserStore on a SQLAlchemy database."""

    def __init__(self, database_url: str) -> None:
        if not _ALLOWED_URL.fullmatch(database_url):
            raise ValueError("DATABASE_URL must start with sqlite:/// or postgresql+psycopg://")
        self._url = make_url(database_url)
        options: dict[str, Any] = {}
        if self._url.get_backend_name() == "sqlite":
            options["connect_args"] = {"check_same_thread": False}
            if not self._url.database or self._url.database == ":memory:":
                options["poolclass"] = StaticPool
        self._engine = create_engine(self._url, **options)
        self._sessions = sessionmaker(self._engine, expire_on_commit=False)
        self._ready = False
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()  # the last-admin check and the change must not interleave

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
            with self._sessions.begin() as session:
                return action(session)
        except (SQLAlchemyError, OSError) as exc:
            raise AuthStoreError("User database operation failed") from exc

    def close(self) -> None:
        self._engine.dispose()

    def count(self) -> int:
        return self._run(lambda s: int(s.scalar(select(func.count()).select_from(UserRow)) or 0))

    def create(self, username: str, password_hash: str, role: Role) -> User:
        """Raises UserExistsError if the name is taken or there are too many users."""

        def action(session: Session) -> User:
            total = int(session.scalar(select(func.count()).select_from(UserRow)) or 0)
            if total >= MAX_USERS:
                raise AuthStoreError("Too many users")
            row = UserRow(
                id=str(uuid.uuid4()),
                username=username,
                password_hash=password_hash,
                role=role.value,
                disabled=False,
                created_at=datetime.now(timezone.utc),
            )
            session.add(row)
            session.flush()
            return _to_user(row)

        with self._write_lock:
            try:
                return self._run(action)
            except AuthStoreError as exc:
                if isinstance(exc.__cause__, IntegrityError):
                    raise UserExistsError(username) from exc
                raise

    def get_record(self, username: str) -> UserRecord | None:
        def action(session: Session) -> UserRecord | None:
            row = session.scalar(select(UserRow).where(UserRow.username == username))
            return UserRecord(_to_user(row), row.password_hash) if row else None

        return self._run(action)

    def get_by_id(self, user_id: str) -> User | None:
        def action(session: Session) -> User | None:
            row = session.get(UserRow, user_id)
            return _to_user(row) if row else None

        return self._run(action)

    def list_users(self) -> list[User]:
        return self._run(lambda s: [_to_user(r) for r in s.scalars(select(UserRow).order_by(UserRow.username))])

    def update(
        self, username: str, role: Role | None = None, disabled: bool | None = None, password_hash: str | None = None
    ) -> User | None:
        """Change a user. Returns None if the user does not exist. Raises LastAdminError."""

        def action(session: Session) -> User | None:
            row = session.scalar(select(UserRow).where(UserRow.username == username))
            if row is None:
                return None
            was_active_admin = row.role == Role.ADMIN.value and not row.disabled
            new_role = role.value if role is not None else row.role
            new_disabled = disabled if disabled is not None else bool(row.disabled)
            will_be_active_admin = new_role == Role.ADMIN.value and not new_disabled
            if was_active_admin and not will_be_active_admin and _active_admins(session) <= 1:
                raise LastAdminError(username)
            row.role = new_role
            row.disabled = new_disabled
            if password_hash is not None:
                row.password_hash = password_hash
            session.flush()
            return _to_user(row)

        with self._write_lock:
            return self._run(action)

    def touch_login(self, user_id: str) -> None:
        def action(session: Session) -> None:
            row = session.get(UserRow, user_id)
            if row is not None:
                row.last_login_at = datetime.now(timezone.utc)

        self._run(action)
