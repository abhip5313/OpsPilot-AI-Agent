"""Data models of the executor."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.approvals.models import Deployment, Person
from app.incidents.models import INCIDENT_ID_PATTERN

EXECUTION_ID_PATTERN = INCIDENT_ID_PATTERN  # execution ids are UUIDs, like incident ids

ExecutionMode = Literal["dry_run", "execute"]
# refused: a rule said no, nothing was sent to the cluster. dry_run_ok: the cluster accepted a server-side dry run.
# dry_run_failed: the cluster rejected the dry run (the approval is NOT spent). succeeded / failed: the real change.
ExecutionStatus = Literal["refused", "dry_run_ok", "dry_run_failed", "succeeded", "failed"]


class ExecutionRequest(BaseModel):
    """What a person sends to dry-run or execute an approval. They must type the Deployment name again."""

    model_config = ConfigDict(extra="forbid")

    executed_by: Person
    confirm_deployment: Deployment


class DeploymentSnapshot(BaseModel):
    """A Deployment as the executor saw it before the change."""

    name: str
    namespace: str
    desired_replicas: int
    ready_replicas: int
    paused: bool


class NewExecution(BaseModel):
    """One attempt, ready to be saved."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: ExecutionMode
    status: ExecutionStatus
    code: str | None = Field(default=None, max_length=40)
    message: str = Field(max_length=500)
    approval_id: str
    incident_id: str
    application_id: str
    cluster_id: str
    namespace: str
    action_type: str
    deployment: str
    executed_by: str
    restarted_at: str | None = None
    before: dict[str, Any] | None = None
    started_at: datetime
    finished_at: datetime


class Execution(BaseModel):
    """A saved attempt. Every attempt is kept, also a refused one."""

    id: str
    mode: str
    status: str
    code: str | None = None
    message: str
    approval_id: str
    incident_id: str
    application_id: str
    cluster_id: str
    namespace: str
    action_type: str
    deployment: str
    executed_by: str
    restarted_at: str | None = None
    before: dict[str, Any] | None = None
    started_at: datetime
    finished_at: datetime


class ExecutionPage(BaseModel):
    """One page of a list. total counts all attempts that match the filters."""

    total: int
    count: int
    items: list[Execution]


@dataclass(frozen=True)
class ExecutionResult:
    """kind is ok (succeeded or dry_run_ok), refused, failed or not_found (no such approval)."""

    kind: Literal["ok", "refused", "failed", "not_found"]
    execution: Execution | None = None