"""Data models of the incident history."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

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

class IncidentTrigger(BaseModel):
    """A problem event, already classified, that is to be recorded in an incident."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: str = Field(min_length=1, max_length=64)
    event_type: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1, max_length=16)
    application_id: ApplicationId
    environment: Environment
    namespace: Namespace | None = None
    signature_id: SignatureId
    cause_rank: int = Field(ge=0, le=10)  # 3 = a cause (OOM, bad image), 0 = only a symptom (crash loop)
    severity: Severity
    title: Title
    finding: Finding


class IncidentEvent(BaseModel):
    """One event that was correlated into an incident."""

    event_id: str
    event_type: str
    source: str
    signature_id: str
    severity: str
    cause_rank: int
    created_at: datetime


class RecordedEvent(BaseModel):
    """What happened when an event was recorded."""

    incident: Incident
    created: bool  # a new incident was opened
    duplicate: bool  # the event was recorded before (a retry): nothing changed
    event_count: int
    new_problem: bool = False  # the incident did not have this problem before (always true for a new incident)
    severity_raised: bool = False  # the incident was already open and this event made its severity higher
    previous_severity: str | None = None  # the severity before this event (only when severity_raised)


AnalysisStatus = Literal["problem_found", "no_problem_found", "no_data", "failed"]


class NewAnalysis(BaseModel):
    """The result of one root cause analysis, ready to be saved."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    trigger: Literal["auto", "manual"]
    status: AnalysisStatus
    root_cause_id: str | None = Field(default=None, max_length=40)
    confidence: str | None = Field(default=None, max_length=8)
    summary: str = Field(default="", max_length=4000)
    diagnosis: dict[str, Any] | None = None  # the complete diagnosis: causes with evidence, plan, similar incidents
    error: str | None = Field(default=None, max_length=300)


class IncidentAnalysis(BaseModel):
    """A saved root cause analysis of an incident. The plan inside only proposes: nothing was executed."""

    id: str
    incident_id: str
    created_at: datetime
    trigger: str
    status: str
    root_cause_id: str | None = None
    confidence: str | None = None
    summary: str
    diagnosis: dict[str, Any] | None = None
    error: str | None = None
