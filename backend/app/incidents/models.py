"""Data models of the incident history."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.events.models import Environment
from app.integrations.loki_logs import NAMESPACE_PATTERN
from app.tools.read_only import ApplicationId

Severity = Literal["critical", "high", "medium", "low"]

APPLICATION_ID_PATTERN = r"^[a-z0-9][a-z0-9-]{1,40}$"  # the same rule as ApplicationId
SIGNATURE_ID_PATTERN = r"^[a-z][a-z0-9_]{1,39}$"  # ids of the log analysis rules, e.g. oom_killed
INCIDENT_ID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"

SignatureId = Annotated[str, StringConstraints(pattern=SIGNATURE_ID_PATTERN)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
Summary = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Finding = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Namespace = Annotated[str, StringConstraints(pattern=NAMESPACE_PATTERN)]


class IncidentStatus(StrEnum):
    """Where an incident is in its life."""

    OPEN = "open"
    INVESTIGATING = "investigating"
    RESOLVED = "resolved"


class IncidentCreate(BaseModel):
    """What is needed to record a new incident. New incidents always start as open."""

    model_config = ConfigDict(extra="forbid")

    title: Title
    application_id: ApplicationId
    environment: Environment
    namespace: Namespace | None = None
    severity: Severity = "medium"
    summary: Summary = ""
    signature_ids: list[SignatureId] = Field(default_factory=list, max_length=10)
    findings: list[Finding] = Field(default_factory=list, max_length=20)

    @field_validator("signature_ids")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))


class IncidentUpdate(BaseModel):
    """A change to an existing incident. At least one field is needed."""

    model_config = ConfigDict(extra="forbid")

    status: IncidentStatus | None = None
    severity: Severity | None = None
    root_cause: Note | None = None
    resolution: Note | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if self.status is None and self.severity is None and self.root_cause is None and self.resolution is None:
            raise ValueError("at least one field must be given")
        return self


class Incident(BaseModel):
    """A stored incident."""

    id: str
    title: str
    application_id: str
    environment: str
    namespace: str | None = None
    severity: str
    status: str
    summary: str
    signature_ids: list[str] = Field(default_factory=list)
    findings: list[str] = Field(default_factory=list)
    root_cause: str | None = None
    resolution: str | None = None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None


class IncidentPage(BaseModel):
    """One page of a list. total counts all incidents that match the filters."""

    total: int
    count: int
    items: list[Incident]


class SimilarIncident(BaseModel):
    """A past incident that shares problems with the one being looked at. score is 0 to 1."""

    incident: Incident
    score: float
    reasons: list[str]