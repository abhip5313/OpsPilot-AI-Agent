"""Data models returned by the Prometheus integration."""

from pydantic import BaseModel, Field


class PromSample(BaseModel):
    """One value of an instant query: the series labels and its number."""

    labels: dict[str, str]
    value: float


class TargetInfo(BaseModel):
    """One scrape target. health is up, down or unknown."""

    job: str
    health: str
    last_error: str | None = None
    scrape_url: str | None = None


class ContainerMetrics(BaseModel):
    """Everything Prometheus knows about one container of one pod."""

    pod: str
    container: str
    restarts: int | None = None
    waiting_reason: str | None = None  # for example CrashLoopBackOff
    last_terminated_reason: str | None = None  # for example OOMKilled
    memory_mib: float | None = None
    memory_limit_mib: float | None = None
    cpu_cores: float | None = None
    oom_killed: bool = False
    crash_looping: bool = False


class DeploymentMetrics(BaseModel):
    name: str
    desired_replicas: int | None = None
    available_replicas: int | None = None
    healthy: bool


class MetricSnapshot(BaseModel):
    """Evidence about one namespace at one moment (input for the later RCA step).

    findings are plain sentences built by fixed rules (no LLM). warnings list
    queries that failed, so a partial snapshot is never mistaken for a full one.
    """

    namespace: str
    taken_at: str
    containers: list[ContainerMetrics] = Field(default_factory=list)
    deployments: list[DeploymentMetrics] = Field(default_factory=list)
    findings: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)