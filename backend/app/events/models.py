"""Normalized event model shared by all event sources."""

import uuid
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# ApplicationId is defined once in the tools module and reused here.
# (It moves to app/core/types.py when the application registry arrives in Module 4.)
from app.tools.read_only import ApplicationId

Severity = Literal["info", "warning", "error"]
Environment = Literal["development", "staging", "production"]


class EventSource(StrEnum):
    """Where an event came from."""

    GITHUB = "github"
    DOCKER = "docker"
    KUBERNETES = "kubernetes"
    PROMETHEUS = "prometheus"
    LOKI = "loki"


class OpsEvent(BaseModel):
    """One validated event about one application in one environment."""

    model_config = ConfigDict(frozen=True)

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    source: EventSource
    event_type: str = Field(min_length=1, max_length=64)
    application_id: ApplicationId
    environment: Environment
    severity_hint: Severity = "info"
    dedup_key: str = Field(min_length=1, max_length=200)
    received_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    data: dict[str, Any] = Field(default_factory=dict)
