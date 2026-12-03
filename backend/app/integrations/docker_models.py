"""Data models returned by the Docker integration."""

from typing import Literal

from pydantic import BaseModel

HealthStatus = Literal["healthy", "unhealthy", "starting", "none"]


class ContainerInfo(BaseModel):
    """State of one container. health is 'none' when no healthcheck is defined."""

    name: str
    short_id: str
    image: str
    status: str
    health: HealthStatus
    application_id: str | None = None
    restart_count: int = 0
    exit_code: int | None = None
    oom_killed: bool = False
    started_at: str | None = None
    finished_at: str | None = None


class ContainerStats(BaseModel):
    """Resource usage of one running container."""

    name: str
    cpu_percent: float
    memory_usage_mb: float
    memory_limit_mb: float | None = None
    memory_percent: float | None = None


class ContainerLogs(BaseModel):
    """Recent log lines of one container (secrets redacted)."""

    name: str
    tail: int
    lines: list[str]