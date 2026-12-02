"""Read-only access to collected events."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import EventSinkDep
from app.events.models import OpsEvent

router = APIRouter(prefix="/api/v1", tags=["events"])


@router.get("/events", response_model=list[OpsEvent])
def list_events(
    sink: EventSinkDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
) -> list[OpsEvent]:
    """Return the most recent events, newest first."""
    return sink.recent(limit)
