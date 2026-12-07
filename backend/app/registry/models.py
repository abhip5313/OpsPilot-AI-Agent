"""Data models of the application registry: clusters and the applications that run on them.

A cluster is a place where applications run (a kind or Minikube cluster now, more later). It only holds
a credentials_ref: the NAME of a kubeconfig that the OpsPilot server knows. A path or a secret is never
stored in the registry or sent through the API.
"""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from app.events.models import Environment
from app.integrations.loki_logs import NAMESPACE_PATTERN
from app.tools.read_only import ApplicationId

ID_PATTERN = r"^[a-z0-9][a-z0-9-]{1,40}$"  # the same rule as ApplicationId
REPOSITORY_PATTERN = r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$"  # owner/name on GitHub

ClusterKind = Literal["kind", "minikube", "other"]
ClusterId = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
CredentialsRef = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Runtime = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Namespace = Annotated[str, StringConstraints(pattern=NAMESPACE_PATTERN)]
Repository = Annotated[str, StringConstraints(pattern=REPOSITORY_PATTERN)]

# These fields of an update may be left out, but if they are sent they need a value.
_NEVER_NULL = ("name", "environment", "cluster_id", "namespace", "active")


class ClusterCreate(BaseModel):
    """A cluster to register."""

    model_config = ConfigDict(extra="forbid")

    id: ClusterId
    name: Name
    kind: ClusterKind = "kind"
    description: Description = ""
    credentials_ref: CredentialsRef | None = None


class Cluster(BaseModel):
    """A registered cluster."""

    id: str
    name: str
    kind: str
    description: str
    credentials_ref: str | None = None
    created_at: datetime


class ApplicationCreate(BaseModel):
    """An application to register. It runs in one namespace of one cluster, in one environment."""

    model_config = ConfigDict(extra="forbid")

    id: ApplicationId
    name: Name
    environment: Environment
    cluster_id: ClusterId
    namespace: Namespace
    repository: Repository | None = None
    runtime: Runtime | None = None


class ApplicationUpdate(BaseModel):
    """A change to a registered application. Only the fields that are sent are changed.

    repository and runtime can be set to null to clear them. The id cannot change. An application is
    never deleted: set active to false to stop watching it, the history stays.
    """

    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    environment: Environment | None = None
    cluster_id: ClusterId | None = None
    namespace: Namespace | None = None
    repository: Repository | None = None
    runtime: Runtime | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def _valid_change(self) -> Self:
        given = self.model_fields_set
        if not given:
            raise ValueError("at least one field must be given")
        for field in _NEVER_NULL:
            if field in given and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be empty")
        return self


class Application(BaseModel):
    """A registered application."""

    id: str
    name: str
    environment: str
    cluster_id: str
    namespace: str
    repository: str | None = None
    runtime: str | None = None
    active: bool
    created_at: datetime
    updated_at: datetime


class ApplicationPage(BaseModel):
    """One page of a list. total counts all applications that match the filters."""

    total: int
    count: int
    items: list[Application]

class ClusterStatus(BaseModel):
    """Result of a read-only reachability check of a cluster."""

    cluster_id: str
    reachable: bool
    namespaces: int | None = None
    detail: str | None = None
