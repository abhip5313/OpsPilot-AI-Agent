"""Data models of the alerts."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.incidents.models import INCIDENT_ID_PATTERN, Severity

ALERT_ID_PATTERN = INCIDENT_ID_PATTERN  # alert ids are UUIDs, like incident ids

AlertKind = Literal["incident_opened", "severity_raised"]
AlertStatus = Literal["new", "acknowledged"]


class NewAlert(BaseModel):
    """An alert that is ready to be saved."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    incident_id: str = Field(min_length=36, max_length=36)
    application_id: str = Field(min_length=1, max_length=64)
    environment: str = Field(min_length=1, max_length=16)
    severity: Severity
    kind: AlertKind
    title: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=1000)


class Alert(BaseModel):
    """A saved alert. delivery says per channel (log, webhook) whether it was sent or failed."""

    id: str
    created_at: datetime
    incident_id: str
    application_id: str
    environment: str
    severity: str
    kind: str
    title: str
    message: str
    status: str
    acknowledged_at: datetime | None = None
    delivery: dict[str, str] = Field(default_factory=dict)


class AlertPage(BaseModel):
    """One page of a list. total counts all alerts that match the filters."""

    total: int
    count: int
    items: list[Alert]