"""Data models of the verification (Step 42)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.approvals.models import Person
from app.incidents.models import INCIDENT_ID_PATTERN

VERIFICATION_ID_PATTERN = INCIDENT_ID_PATTERN  # verification ids are UUIDs, like incident ids

# resolved: the rollout is complete and every new pod is healthy.
# not_resolved: a new pod has a problem (crash loop, OOMKilled, image error, restarted again).
# pending: the rollout is not finished and nothing is wrong yet.
# unknown: the cluster could not be read, or there is nothing to judge (Deployment missing or scaled to 0).
Verdict = Literal["resolved", "not_resolved", "pending", "unknown"]


class VerificationRequest(BaseModel):
    """What a person sends to verify an execution. wait_seconds is how long to keep checking while the rollout runs."""

    model_config = ConfigDict(extra="forbid")

    verified_by: Person
    wait_seconds: int = Field(default=0, ge=0, le=600)


class PodCheck(BaseModel):
    """One pod of the Deployment as the check saw it."""

    name: str
    status: str
    ready: bool
    restart_count: int
    new: bool  # created by the rollout (after the restart)
    problem: str | None = None


class Observation(BaseModel):
    """What one look at the cluster found."""

    verdict: Verdict
    message: str
    desired_replicas: int | None = None
    ready_replicas: int | None = None
    updated_replicas: int | None = None
    unavailable_replicas: int | None = None
    pods: list[PodCheck] = Field(default_factory=list)


class NewVerification(BaseModel):
    """One verification, ready to be saved."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    execution_id: str
    approval_id: str
    incident_id: str
    application_id: str
    cluster_id: str
    namespace: str
    deployment: str
    verified_by: str
    verdict: Verdict
    message: str = Field(max_length=500)
    attempts: int = Field(ge=1)
    incident_resolved: bool = False
    observation: dict[str, Any] | None = None
    started_at: datetime
    finished_at: datetime


class Verification(BaseModel):
    """A saved verification."""

    id: str
    execution_id: str
    approval_id: str
    incident_id: str
    application_id: str
    cluster_id: str
    namespace: str
    deployment: str
    verified_by: str
    verdict: str
    message: str
    attempts: int
    incident_resolved: bool
    observation: dict[str, Any] | None = None
    started_at: datetime
    finished_at: datetime


class VerificationPage(BaseModel):
    """One page of a list. total counts all verifications that match the filters."""

    total: int
    count: int
    items: list[Verification]


@dataclass(frozen=True)
class VerificationResult:
    """kind is ok (saved), refused (the execution cannot be verified, see code) or not_found (no such execution)."""

    kind: Literal["ok", "refused", "not_found"]
    verification: Verification | None = None
    code: str | None = None
    message: str | None = None