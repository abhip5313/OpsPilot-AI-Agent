"""Operator notes endpoints (long-term memory written by people, read by the agent)."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Response

from app.api.deps import NoteStoreDep
from app.core.audit import audit_event
from app.core.exceptions import MemoryStoreError
from app.incidents.models import INCIDENT_ID_PATTERN
from app.memory.notes import SCOPE_PATTERN, Note, NoteCreate

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])

NoteId = Annotated[str, Path(pattern=INCIDENT_ID_PATTERN)]  # notes use the same id format as incidents


@contextmanager
def _http_errors() -> Iterator[None]:
    try:
        yield
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid note request") from exc
    except MemoryStoreError as exc:
        raise HTTPException(status_code=503, detail="The notes database is not available") from exc


@router.post("/notes", response_model=Note, status_code=201)
def add_note(body: NoteCreate, store: NoteStoreDep) -> Note:
    """Remember a note for one application or for everything (scope global). Secrets are redacted."""
    with _http_errors():
        note = store.add(body)
    # The text of the note is not written to the audit log.
    audit_event("note_added", note_id=note.id, scope=note.scope, chars=len(note.text))
    return note


@router.get("/notes", response_model=list[Note])
def list_notes(
    store: NoteStoreDep,
    scope: Annotated[str | None, Query(pattern=SCOPE_PATTERN)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[Note]:
    """Notes, newest first, optionally of one scope."""
    with _http_errors():
        return store.list_notes(scope, limit)


@router.delete("/notes/{note_id}", status_code=204)
def delete_note(note_id: NoteId, store: NoteStoreDep) -> Response:
    """Forget one note."""
    with _http_errors():
        deleted = store.delete(note_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Note not found")
    audit_event("note_deleted", note_id=note_id)
    return Response(status_code=204)