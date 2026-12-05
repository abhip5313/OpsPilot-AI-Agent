"""Operator notes: long-term memory that a person writes and the agent can only read.

Examples: "demo-api needs 256Mi of memory", "the staging database is rebuilt every Sunday". A note belongs to
one application or to "global". The agent has no tool that writes or deletes notes: text that a language model
could be tricked into saving would otherwise stay in memory for good. Notes are redacted before they are
saved, live in the same database as the incident history (table memory_notes) and are opened on first use.
"""

import re
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Protocol, TypeVar

from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import DateTime, Integer, String, Text, create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.exceptions import MemoryStoreError
from app.core.redact import redact_secrets

T = TypeVar("T")

SCOPE_PATTERN = r"^(global|[a-z0-9][a-z0-9-]{1,40})$"
MAX_LIST = 100
MAX_FOR_APPLICATION = 50
_ALLOWED_URL = re.compile(r"^(sqlite://|sqlite:///\S+|postgresql\+psycopg://\S+)$")

NoteScope = Annotated[str, StringConstraints(pattern=SCOPE_PATTERN)]
NoteText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]


class NoteCreate(BaseModel):
    """A note to remember. scope is an application id or global."""

    model_config = ConfigDict(extra="forbid")

    scope: NoteScope = "global"
    text: NoteText


class Note(BaseModel):
    """A stored note."""

    id: str
    scope: str
    text: str
    created_at: datetime


class NoteStore(Protocol):
    """What the rest of OpsPilot may ask of the notes."""

    def add(self, data: NoteCreate) -> Note: ...

    def list_notes(self, scope: str | None = None, limit: int = 50) -> list[Note]: ...

    def notes_for(self, application_id: str, limit: int = 10) -> list[Note]: ...

    def delete(self, note_id: str) -> bool: ...

    def close(self) -> None: ...


class Base(DeclarativeBase):
    pass


class NoteRow(Base):
    __tablename__ = "memory_notes"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    scope: Mapped[str] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _to_note(row: NoteRow) -> Note:
    created = row.created_at if row.created_at.tzinfo is not None else row.created_at.replace(tzinfo=timezone.utc)
    return Note(id=row.id, scope=row.scope, text=row.text, created_at=created)


class SqlNoteStore:
    """NoteStore on a SQLAlchemy database (the same DATABASE_URL as the incident history)."""

    def __init__(self, database_url: str) -> None:
        """Raises ValueError for an unsupported URL. No connection is made here."""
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
            raise MemoryStoreError("Notes database operation failed") from exc

    def add(self, data: NoteCreate) -> Note:
        row = NoteRow(
            id=str(uuid.uuid4()),
            scope=data.scope,
            text=redact_secrets(data.text),
            created_at=datetime.now(timezone.utc),
        )

        def action(session: Session) -> Note:
            session.add(row)
            session.flush()
            return _to_note(row)

        return self._run(action)

    def list_notes(self, scope: str | None = None, limit: int = 50) -> list[Note]:
        """Notes, newest first. Raises ValueError for a limit outside 1 to 100."""
        if not 1 <= limit <= MAX_LIST:
            raise ValueError(f"limit must be between 1 and {MAX_LIST}")

        def action(session: Session) -> list[Note]:
            query = select(NoteRow)
            if scope is not None:
                query = query.where(NoteRow.scope == scope)
            return [_to_note(row) for row in session.scalars(query.order_by(NoteRow.seq.desc()).limit(limit)).all()]

        return self._run(action)

    def notes_for(self, application_id: str, limit: int = 10) -> list[Note]:
        """The notes of one application and the global notes, newest first. limit is 1 to 50."""
        if not 1 <= limit <= MAX_FOR_APPLICATION:
            raise ValueError(f"limit must be between 1 and {MAX_FOR_APPLICATION}")

        def action(session: Session) -> list[Note]:
            query = select(NoteRow).where(NoteRow.scope.in_([application_id, "global"]))
            return [_to_note(row) for row in session.scalars(query.order_by(NoteRow.seq.desc()).limit(limit)).all()]

        return self._run(action)

    def delete(self, note_id: str) -> bool:
        """Delete one note. Returns False if it does not exist."""

        def action(session: Session) -> bool:
            row = session.scalars(select(NoteRow).where(NoteRow.id == note_id)).first()
            if row is None:
                return False
            session.delete(row)
            return True

        return self._run(action)

    def close(self) -> None:
        self._engine.dispose()