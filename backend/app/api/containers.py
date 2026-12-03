"""Read-only Docker endpoints."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from app.api.deps import DockerReaderDep
from app.core.audit import audit_event
from app.core.exceptions import ContainerNotFoundError, DockerUnavailableError
from app.integrations.docker_models import ContainerInfo, ContainerLogs, ContainerStats
from app.integrations.docker_reader import MAX_LOG_TAIL

router = APIRouter(prefix="/api/v1/docker", tags=["docker"])

# Same character set Docker allows for container names.
ContainerName = Annotated[str, Path(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn Docker integration errors into HTTP errors."""
    try:
        yield
    except ContainerNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Container not found") from exc
    except DockerUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Docker is not available") from exc


@router.get("/containers", response_model=list[ContainerInfo])
def list_containers(
    reader: DockerReaderDep,
    include_stopped: Annotated[bool, Query(alias="all")] = False,
) -> list[ContainerInfo]:
    """List containers. Use ?all=true to include stopped ones."""
    with _http_errors():
        return reader.list_containers(include_stopped=include_stopped)


@router.get("/containers/{name}", response_model=ContainerInfo)
def get_container(name: ContainerName, reader: DockerReaderDep) -> ContainerInfo:
    """Return status, health and restart information of one container."""
    with _http_errors():
        return reader.get_container(name)


@router.get("/containers/{name}/logs", response_model=ContainerLogs)
def get_container_logs(
    name: ContainerName,
    reader: DockerReaderDep,
    tail: Annotated[int, Query(ge=1, le=MAX_LOG_TAIL)] = 100,
) -> ContainerLogs:
    """Return the last log lines of a container (secrets are redacted)."""
    with _http_errors():
        logs = reader.get_logs(name, tail=tail)
    audit_event("docker_logs_read", container=name, tail=tail)
    return logs


@router.get("/containers/{name}/stats", response_model=ContainerStats)
def get_container_stats(name: ContainerName, reader: DockerReaderDep) -> ContainerStats:
    """Return CPU and memory usage of a running container."""
    with _http_errors():
        return reader.get_stats(name)