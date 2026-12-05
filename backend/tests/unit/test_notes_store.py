"""Unit tests for the operator notes (real SQLAlchemy, SQLite file in a temporary folder)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from app.core.exceptions import MemoryStoreError
from app.memory.notes import NoteCreate, SqlNoteStore


def url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlNoteStore]:
    opened = SqlNoteStore(url(tmp_path / "data" / "notes.db"))
    yield opened
    opened.close()


def test_add_and_list_newest_first(store: SqlNoteStore) -> None:
    first = store.add(NoteCreate(scope="demo-api", text="demo-api needs 256Mi of memory"))
    second = store.add(NoteCreate(text="The staging database is rebuilt every Sunday"))
    assert (first.scope, second.scope) == ("demo-api", "global")
    assert first.created_at.tzinfo is not None and len(first.id) == 36
    assert [n.id for n in store.list_notes()] == [second.id, first.id]
    assert [n.id for n in store.list_notes(scope="demo-api")] == [first.id]
    assert [n.id for n in store.list_notes(limit=1)] == [second.id]


def test_notes_for_an_application_include_the_global_ones(store: SqlNoteStore) -> None:
    mine = store.add(NoteCreate(scope="demo-api", text="note about demo-api"))
    store.add(NoteCreate(scope="other-app", text="note about another application"))
    everyone = store.add(NoteCreate(scope="global", text="note for everyone"))
    assert [n.id for n in store.notes_for("demo-api")] == [everyone.id, mine.id]
    assert [n.id for n in store.notes_for("nobody")] == [everyone.id]


def test_secrets_are_redacted(store: SqlNoteStore) -> None:
    note = store.add(NoteCreate(text="the admin password=hunter2secret was rotated"))
    assert "hunter2secret" not in note.text and "[REDACTED]" in note.text
    assert "hunter2secret" not in store.list_notes()[0].text


def test_delete(store: SqlNoteStore) -> None:
    note = store.add(NoteCreate(text="a note that is not needed any more"))
    assert store.delete(note.id) is True
    assert store.delete(note.id) is False
    assert store.list_notes() == []


@pytest.mark.parametrize("limit", [0, 101])
def test_invalid_limits(store: SqlNoteStore, limit: int) -> None:
    with pytest.raises(ValueError):
        store.list_notes(limit=limit)
    with pytest.raises(ValueError):
        store.notes_for("demo-api", limit=limit)


@pytest.mark.parametrize(
    "data",
    [
        {"text": "ab"},
        {"text": "x" * 1001},
        {"scope": "Bad Scope", "text": "valid text"},
        {"scope": "demo-api"},
        {"text": "valid text", "extra": 1},
    ],
)
def test_invalid_notes_are_refused(data: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        NoteCreate(**data)  # type: ignore[arg-type]


def test_notes_survive_reopening(tmp_path: Path) -> None:
    path = url(tmp_path / "notes.db")
    first = SqlNoteStore(path)
    note = first.add(NoteCreate(text="remember this after a restart"))
    first.close()
    second = SqlNoteStore(path)
    try:
        assert [n.id for n in second.list_notes()] == [note.id]
    finally:
        second.close()


def test_unsupported_urls_and_broken_databases(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="DATABASE_URL"):
        SqlNoteStore("mysql://u:p@h/db")
    broken = SqlNoteStore(url(tmp_path))  # a folder, not a database file
    try:
        with pytest.raises(MemoryStoreError):
            broken.list_notes()
    finally:
        broken.close()