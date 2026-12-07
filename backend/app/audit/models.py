"""Data models of the audit log."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AuditEntry(BaseModel):
    """One audit record. details holds the values of the event (secrets are redacted before they are kept)."""

    id: int
    created_at: datetime
    event: str
    incident_id: str | None = None
    application_id: str | None = None
    actor: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class AuditPage(BaseModel):
    """One page of a list. total counts all records that match the filters."""

    total: int
    count: int
    items: list[AuditEntry]