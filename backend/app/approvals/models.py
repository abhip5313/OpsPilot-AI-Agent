"""Data models of the approvals.

An approval is a request to make ONE change, decided by a person. Approving changes nothing in the cluster: the
controlled executor (Step 41) is the only code that can act on an approval, only for an allowlisted action, only
once and only while the approval is valid. There is still no login (Module 5): decided_by is a name that the
caller gives, kept in the audit log, and it is not proof of identity.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.incidents.models import INCIDENT_ID_PATTERN

APPROVAL_ID_PATTERN = INCIDENT_ID_PATTERN  # approval ids are UUIDs, like incident ids

# The only change that can be requested now. A new action must be added here AND to the executor (Step 41).
ActionType = Literal["rollout_restart"]
# pending, approved and rejected are saved. expired (nobody decided in time, or an approval that was not used in
# time) and used (the executor ran it) are worked out from the dates.
ApprovalStatus = Literal["pending", "approved", "rejected", "expired", "used"]

DEPLOYMENT_PATTERN = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"
PERSON_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9 ._@-]{1,59}$"

Deployment = Annotated[str, StringConstraints(pattern=DEPLOYMENT_PATTERN)]
Person = Annotated[str, StringConstraints(strip_whitespace=True, pattern=PERSON_PATTERN)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
OptionalComment = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
RequiredComment = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class ApprovalRequest(BaseModel):
    """What a person sends to ask for a change. The namespace and cluster come from the registry, never from here."""

    model_config = ConfigDict(extra="forbid")

    action_type: ActionType = "rollout_restart"
    deployment: Deployment
    reason: Reason
    requested_by: Person


class ApproveBody(BaseModel):
    """What a person sends to approve."""

    model_config = ConfigDict(extra="forbid")

    decided_by: Person
    comment: OptionalComment | None = None


class RejectBody(BaseModel):
    """What a person sends to reject. A reason is required."""

    model_config = ConfigDict(extra="forbid")

    decided_by: Person
    comment: RequiredComment


class NewApproval(BaseModel):
    """A request that is ready to be saved (made by the service from the incident and the registry)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    incident_id: str
    analysis_id: str | None = None
    root_cause_id: str | None = None
    application_id: str
    environment: str
    cluster_id: str
    namespace: str
    action_type: ActionType
    deployment: str
    reason: str
    requested_by: str


class Approval(BaseModel):
    """A saved request. status is worked out from the saved state and the dates at the time of reading."""

    id: str
    incident_id: str
    analysis_id: str | None = None
    root_cause_id: str | None = None
    application_id: str
    environment: str
    cluster_id: str
    namespace: str
    action_type: str
    deployment: str
    reason: str
    requested_by: str
    status: str
    created_at: datetime
    expires_at: datetime
    decided_by: str | None = None
    decided_at: datetime | None = None
    decision_comment: str | None = None
    valid_until: datetime | None = None
    used_at: datetime | None = None


class ApprovalPage(BaseModel):
    """One page of a list. total counts all approvals that match the filters."""

    total: int
    count: int
    items: list[Approval]


@dataclass(frozen=True)
class CreateOutcome:
    """kind is created, or duplicate when the same request is already waiting for a decision."""

    kind: Literal["created", "duplicate"]
    approval: Approval


@dataclass(frozen=True)
class DecisionOutcome:
    """kind is decided, not_found, not_pending (already approved, rejected or used) or expired."""

    kind: Literal["decided", "not_found", "not_pending", "expired"]
    approval: Approval | None = None