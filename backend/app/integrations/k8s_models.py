"""Data models returned by the Kubernetes integration."""

from pydantic import BaseModel


class NamespaceInfo(BaseModel):
    name: str
    status: str


class ContainerStatusInfo(BaseModel):
    """State of one container in a pod, including why it last died."""

    name: str
    ready: bool
    restart_count: int
    state: str  # running | waiting | terminated | unknown
    reason: str | None = None  # for example CrashLoopBackOff, ImagePullBackOff
    message: str | None = None
    last_termination_reason: str | None = None  # for example OOMKilled
    last_exit_code: int | None = None
    last_terminated_at: str | None = None


class PodInfo(BaseModel):
    """One pod. status_summary matches the STATUS column of kubectl get pods."""

    name: str
    namespace: str
    application_id: str | None = None
    phase: str
    status_summary: str
    ready: bool
    restart_count: int
    node: str | None = None
    created_at: str | None = None
    containers: list[ContainerStatusInfo]


class DeploymentInfo(BaseModel):
    name: str
    namespace: str
    application_id: str | None = None
    desired_replicas: int
    ready_replicas: int
    updated_replicas: int
    available_replicas: int
    unavailable_replicas: int
    healthy: bool
    conditions: list[str]


class K8sEventInfo(BaseModel):
    type: str
    reason: str
    message: str
    object_kind: str
    object_name: str
    count: int
    first_seen: str | None = None
    last_seen: str | None = None


class PodLogs(BaseModel):
    """Recent log lines of a pod container (secrets redacted)."""

    namespace: str
    pod: str
    container: str | None = None
    previous: bool
    tail: int
    lines: list[str]