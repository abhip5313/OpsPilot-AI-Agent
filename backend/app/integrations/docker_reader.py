"""Read-only access to the local Docker engine.

Only listing, inspecting, reading logs and reading stats are implemented.
There is deliberately no start, stop, restart or delete method.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Protocol

import docker
from docker.errors import DockerException, NotFound
from pydantic import TypeAdapter, ValidationError
from requests.exceptions import RequestException

from app.core.exceptions import ContainerNotFoundError, DockerUnavailableError
from app.core.redact import sanitize_log_line
from app.integrations.docker_models import ContainerInfo, ContainerLogs, ContainerStats
from app.tools.read_only import ApplicationId

# A container labelled with this key belongs to a registered OpsPilot application.
APPLICATION_LABEL = "opspilot.application"
MAX_LOG_TAIL = 500

_MB = 1024 * 1024
_APPLICATION_ID = TypeAdapter(ApplicationId)
_KNOWN_HEALTH = frozenset({"healthy", "unhealthy", "starting"})


class DockerReader(Protocol):
    """What the rest of OpsPilot may ask of Docker."""

    def list_containers(self, include_stopped: bool = False) -> list[ContainerInfo]: ...

    def get_container(self, name: str) -> ContainerInfo: ...

    def get_logs(self, name: str, tail: int = 100) -> ContainerLogs: ...

    def get_stats(self, name: str) -> ContainerStats: ...


def _dig(data: Any, *keys: str) -> Any:
    """Safely read a nested value from dictionaries; returns None if missing."""
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _num(value: Any) -> float:
    """Return value as float, or 0.0 if it is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def _clean_time(value: Any) -> str | None:
    """Docker uses year 0001 for 'never happened'; report that as None."""
    if not isinstance(value, str) or value.startswith("0001-01-01"):
        return None
    return value


def _application_id(labels: Any) -> str | None:
    """Read and validate the OpsPilot application label."""
    if not isinstance(labels, dict):
        return None
    value = labels.get(APPLICATION_LABEL)
    if not isinstance(value, str):
        return None
    try:
        return _APPLICATION_ID.validate_python(value)
    except ValidationError:
        return None


def _to_info(container: Any) -> ContainerInfo:
    """Build ContainerInfo from a container's full inspect data."""
    container.reload()  # list() returns a summary; reload() fetches the full details
    attrs = container.attrs or {}
    state = attrs.get("State") or {}
    config = attrs.get("Config") or {}

    health_status = _dig(state, "Health", "Status")
    exit_code = state.get("ExitCode")
    return ContainerInfo(
        name=str(attrs.get("Name") or container.name).lstrip("/"),
        short_id=str(attrs.get("Id") or "")[:12],
        image=str(config.get("Image") or ""),
        status=str(state.get("Status") or "unknown"),
        health=health_status if health_status in _KNOWN_HEALTH else "none",
        application_id=_application_id(config.get("Labels")),
        restart_count=int(_num(attrs.get("RestartCount"))),
        exit_code=exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None,
        oom_killed=bool(state.get("OOMKilled")),
        started_at=_clean_time(state.get("StartedAt")),
        finished_at=_clean_time(state.get("FinishedAt")),
    )


def compute_stats(name: str, raw: dict[str, Any]) -> ContainerStats:
    """Turn Docker's raw stats sample into CPU percent and memory numbers.

    CPU% follows the same formula as `docker stats`. Memory excludes the
    page cache (inactive file) so it matches what `docker stats` shows.
    """
    cpu_delta = _num(_dig(raw, "cpu_stats", "cpu_usage", "total_usage")) - _num(
        _dig(raw, "precpu_stats", "cpu_usage", "total_usage")
    )
    system_delta = _num(_dig(raw, "cpu_stats", "system_cpu_usage")) - _num(
        _dig(raw, "precpu_stats", "system_cpu_usage")
    )
    percpu = _dig(raw, "cpu_stats", "cpu_usage", "percpu_usage")
    online_cpus = (
        _num(_dig(raw, "cpu_stats", "online_cpus")) or float(len(percpu) if isinstance(percpu, list) else 0) or 1.0
    )
    cpu_percent = (cpu_delta / system_delta) * online_cpus * 100.0 if cpu_delta > 0 and system_delta > 0 else 0.0

    usage = _num(_dig(raw, "memory_stats", "usage"))
    mem_details = _dig(raw, "memory_stats", "stats")
    mem_details = mem_details if isinstance(mem_details, dict) else {}
    cache = (
        _num(mem_details.get("inactive_file"))
        or _num(mem_details.get("total_inactive_file"))
        or _num(mem_details.get("cache"))
    )
    working_set = max(usage - cache, 0.0)
    limit = _num(_dig(raw, "memory_stats", "limit"))

    return ContainerStats(
        name=name,
        cpu_percent=round(cpu_percent, 2),
        memory_usage_mb=round(working_set / _MB, 2),
        memory_limit_mb=round(limit / _MB, 2) if limit > 0 else None,
        memory_percent=round(working_set / limit * 100.0, 2) if limit > 0 else None,
    )


class DockerSdkReader:
    """DockerReader backed by the Docker SDK for Python.

    The connection to Docker is created lazily on first use, so the API starts
    fine even when Docker is not running.
    """

    def __init__(self, client_factory: Callable[[], Any] = docker.from_env) -> None:
        self._client_factory = client_factory
        self._client: Any | None = None

    @contextmanager
    def _errors(self, name: str = "container") -> Iterator[None]:
        """Translate Docker SDK errors into OpsPilot errors."""
        try:
            yield
        except NotFound as exc:
            raise ContainerNotFoundError(name) from exc
        except (DockerException, RequestException, OSError) as exc:
            self._client = None  # reconnect on the next call (Docker may have restarted)
            raise DockerUnavailableError(f"Docker request failed: {type(exc).__name__}") from exc

    def _get_client(self) -> Any:
        if self._client is None:
            with self._errors():
                self._client = self._client_factory()
        return self._client

    def list_containers(self, include_stopped: bool = False) -> list[ContainerInfo]:
        with self._errors():
            containers = self._get_client().containers.list(all=include_stopped)
            return sorted((_to_info(c) for c in containers), key=lambda info: info.name)

    def get_container(self, name: str) -> ContainerInfo:
        with self._errors(name):
            return _to_info(self._get_client().containers.get(name))

    def get_logs(self, name: str, tail: int = 100) -> ContainerLogs:
        safe_tail = max(1, min(tail, MAX_LOG_TAIL))
        with self._errors(name):
            container = self._get_client().containers.get(name)
            raw = container.logs(stdout=True, stderr=True, tail=safe_tail, timestamps=True)
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        lines = [sanitize_log_line(line) for line in text.splitlines()]
        return ContainerLogs(name=name, tail=safe_tail, lines=lines)

    def get_stats(self, name: str) -> ContainerStats:
        with self._errors(name):
            container = self._get_client().containers.get(name)
            raw = container.stats(stream=False)
        return compute_stats(name, raw if isinstance(raw, dict) else {})