"""Unit tests for DockerSdkReader using fake Docker SDK objects."""

from typing import Any

import pytest
from docker.errors import DockerException, NotFound

from app.core.exceptions import ContainerNotFoundError, DockerUnavailableError
from app.integrations.docker_reader import MAX_LOG_TAIL, DockerSdkReader


class FakeContainer:
    """Mimics the parts of docker.models.containers.Container we use."""

    def __init__(self, attrs: dict[str, Any], logs: bytes = b"", stats: dict[str, Any] | None = None) -> None:
        self.attrs = attrs
        self.name = attrs["Name"].lstrip("/")
        self._logs = logs
        self._stats = stats or {}
        self.logs_kwargs: dict[str, Any] = {}

    def reload(self) -> None:
        return None

    def logs(self, **kwargs: Any) -> bytes:
        self.logs_kwargs = kwargs
        return self._logs

    def stats(self, stream: bool = False) -> dict[str, Any]:
        return self._stats


class FakeContainers:
    def __init__(self, items: list[FakeContainer]) -> None:
        self._items = items

    def list(self, all: bool = False) -> list[FakeContainer]:
        return [c for c in self._items if all or c.attrs["State"]["Running"]]

    def get(self, name: str) -> FakeContainer:
        for container in self._items:
            if container.name == name:
                return container
        raise NotFound("no such container")


class FakeClient:
    def __init__(self, items: list[FakeContainer]) -> None:
        self.containers = FakeContainers(items)


def make_container(
    name: str,
    *,
    running: bool = True,
    health: str | None = None,
    labels: dict[str, str] | None = None,
    restarts: int = 0,
    exit_code: int = 0,
    oom: bool = False,
    logs: bytes = b"",
    stats: dict[str, Any] | None = None,
) -> FakeContainer:
    state: dict[str, Any] = {
        "Status": "running" if running else "exited",
        "Running": running,
        "ExitCode": exit_code,
        "OOMKilled": oom,
        "StartedAt": "2026-12-02T10:00:00Z",
        "FinishedAt": "0001-01-01T00:00:00Z",
    }
    if health:
        state["Health"] = {"Status": health}
    attrs = {
        "Id": "abcdef1234567890" * 4,
        "Name": f"/{name}",
        "RestartCount": restarts,
        "State": state,
        "Config": {"Image": "alpine:3.20", "Labels": labels or {}},
    }
    return FakeContainer(attrs, logs=logs, stats=stats)


def reader_for(*items: FakeContainer) -> DockerSdkReader:
    return DockerSdkReader(client_factory=lambda: FakeClient(list(items)))


def test_lists_only_running_containers_by_default() -> None:
    reader = reader_for(make_container("demo-api"), make_container("old", running=False))
    assert [c.name for c in reader.list_containers()] == ["demo-api"]


def test_lists_stopped_containers_when_requested() -> None:
    reader = reader_for(make_container("old", running=False), make_container("demo-api"))
    assert [c.name for c in reader.list_containers(include_stopped=True)] == ["demo-api", "old"]


def test_unhealthy_status_is_reported() -> None:
    reader = reader_for(make_container("demo-api", health="unhealthy"))
    assert reader.get_container("demo-api").health == "unhealthy"


def test_missing_healthcheck_is_reported_as_none() -> None:
    reader = reader_for(make_container("demo-api"))
    assert reader.get_container("demo-api").health == "none"


def test_application_label_is_mapped() -> None:
    reader = reader_for(make_container("c1", labels={"opspilot.application": "demo-api"}))
    assert reader.get_container("c1").application_id == "demo-api"


def test_invalid_application_label_is_ignored() -> None:
    reader = reader_for(make_container("c1", labels={"opspilot.application": "Bad_ID"}))
    assert reader.get_container("c1").application_id is None


def test_restart_oom_and_exit_fields() -> None:
    container = make_container("demo-api", running=False, restarts=7, exit_code=137, oom=True)
    info = reader_for(container).get_container("demo-api")
    assert info.restart_count == 7
    assert info.exit_code == 137
    assert info.oom_killed is True
    assert info.status == "exited"
    assert info.started_at == "2026-12-02T10:00:00Z"
    assert info.finished_at is None
    assert info.short_id == "abcdef123456"


def test_missing_container_raises_not_found() -> None:
    reader = reader_for(make_container("demo-api"))
    with pytest.raises(ContainerNotFoundError):
        reader.get_container("nope")


def test_logs_are_redacted_and_tail_is_capped() -> None:
    container = make_container("demo-api", logs=b"2026 INFO ok\n2026 INFO password=hunter2\n")
    logs = reader_for(container).get_logs("demo-api", tail=99999)
    assert logs.tail == MAX_LOG_TAIL
    assert container.logs_kwargs["tail"] == MAX_LOG_TAIL
    assert len(logs.lines) == 2
    assert "hunter2" not in " ".join(logs.lines)


def test_stats_are_computed() -> None:
    raw = {
        "cpu_stats": {"cpu_usage": {"total_usage": 200_000_000}, "system_cpu_usage": 2_000_000_000, "online_cpus": 2},
        "precpu_stats": {"cpu_usage": {"total_usage": 100_000_000}, "system_cpu_usage": 1_000_000_000},
        "memory_stats": {"usage": 104857600, "limit": 419430400, "stats": {"inactive_file": 20971520}},
    }
    stats = reader_for(make_container("demo-api", stats=raw)).get_stats("demo-api")
    assert stats.cpu_percent == 20.0
    assert stats.memory_usage_mb == 80.0
    assert stats.memory_limit_mb == 400.0
    assert stats.memory_percent == 20.0


def test_stats_handle_missing_data() -> None:
    stats = reader_for(make_container("demo-api", stats={})).get_stats("demo-api")
    assert stats.cpu_percent == 0.0
    assert stats.memory_usage_mb == 0.0
    assert stats.memory_limit_mb is None


def test_docker_unavailable_is_translated() -> None:
    def boom() -> Any:
        raise DockerException("daemon not running")

    with pytest.raises(DockerUnavailableError):
        DockerSdkReader(client_factory=boom).list_containers()