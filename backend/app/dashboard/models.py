"""Data models of the dashboard APIs. Everything here is a read-only summary of data that other stores own."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.incidents.models import Incident

# healthy: no active incident. degraded: at least one active incident. critical: an active incident of severity critical.
HealthState = Literal["healthy", "degraded", "critical"]
ApplicationState = Literal["healthy", "degraded", "critical", "inactive"]


class SeverityCounts(BaseModel):
    """How many items there are of each severity."""

    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0

    @property
    def total(self) -> int:
        return self.critical + self.high + self.medium + self.low


class IncidentSummary(BaseModel):
    """Incident numbers. active = open + investigating."""

    open: int = 0
    investigating: int = 0
    resolved: int = 0
    active: int = 0
    active_by_severity: SeverityCounts = Field(default_factory=SeverityCounts)


class AlertSummary(BaseModel):
    """Alerts nobody has acknowledged yet."""

    new: int = 0
    new_by_severity: SeverityCounts = Field(default_factory=SeverityCounts)


class ApprovalSummary(BaseModel):
    """Requests for a change that wait for a decision (not expired)."""

    pending: int = 0


class RegistrySummary(BaseModel):
    """What is registered."""

    applications_total: int = 0
    applications_active: int = 0
    clusters: int = 0


class Overview(BaseModel):
    """The numbers of the overview page. version changes whenever anything shown here changes."""

    generated_at: datetime
    version: str
    health: HealthState
    incidents: IncidentSummary
    alerts: AlertSummary
    approvals: ApprovalSummary
    registry: RegistrySummary
    recent_incidents: list[Incident]


class ApplicationHealth(BaseModel):
    """One registered application and the active incidents it has."""

    id: str
    name: str
    environment: str
    cluster_id: str
    namespace: str
    active: bool
    state: ApplicationState
    active_incidents: int
    highest_severity: str | None = None
    latest_incident: Incident | None = None


class ApplicationHealthPage(BaseModel):
    """All applications with their state. truncated is true if some data was left out because of the safety limits."""

    generated_at: datetime
    total: int
    items: list[ApplicationHealth]
    truncated: bool = False
