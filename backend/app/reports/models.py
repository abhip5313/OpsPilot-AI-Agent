"""Data models of the incident report (Step 42)."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.approvals.models import Approval
from app.incidents.models import Incident, IncidentEvent
from app.remediation.models import Execution
from app.verification.models import Verification


class TimelineEntry(BaseModel):
    """One thing that happened, in time order."""

    at: datetime
    kind: str  # incident, event, analysis, approval, execution, verification
    text: str


class AnalysisSummary(BaseModel):
    """The latest root cause analysis, short."""

    created_at: datetime
    trigger: str
    status: str
    root_cause_id: str | None = None
    confidence: str | None = None
    summary: str = ""


class IncidentReport(BaseModel):
    """Everything known about one incident. Built only from stored facts: the report never invents a cause."""

    generated_at: datetime
    incident: Incident
    outcome: str
    root_cause: str | None = None
    latest_analysis: AnalysisSummary | None = None
    event_count: int
    events: list[IncidentEvent] = Field(default_factory=list)
    approvals: list[Approval] = Field(default_factory=list)
    executions: list[Execution] = Field(default_factory=list)
    verifications: list[Verification] = Field(default_factory=list)
    timeline: list[TimelineEntry] = Field(default_factory=list)
    audit_records: int = 0