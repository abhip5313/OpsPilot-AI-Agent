"""API tests for the read-only Docker endpoints (fake reader, no Docker needed)."""

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import ContainerNotFoundError, DockerUnavailableError
from app.integrations.docker_models import ContainerInfo, ContainerLogs, ContainerStats
from app.main import create_app
from tests.fakes import RecordingFakeModel

BASE = "/api/v1/docker"

DEMO = ContainerInfo(
    name="demo-api",
    short_id="abcdef123456",
    image="alpine:3.20",
    status="running",
    health="unhealthy",
    application_id="demo-api",
    restart_count=3,
)


class FakeReader:
    def __init__(self, error: Exception | None = None) -> None:
        self._error = error
        self.last_include_stopped: bool | None = None
        self.last_tail: int | None = None

    def _maybe_fail(self) -> None:
        if self._error is not None:
            raise self._error

    def list_containers(self, include_stopped: bool = False) -> list[ContainerInfo]:
        self._maybe_fail()
        self.last_include_stopped = include_stopped
        return [DEMO]

    def get_container(self, name: str) -> ContainerInfo:
        self._maybe_fail()
        if name != "demo-api":
            raise ContainerNotFoundError(name)
        return DEMO

    def get_logs(self, name: str, tail: int = 100) -> ContainerLogs:
        self._maybe_fail()
        self.last_tail = tail
        return ContainerLogs(name=name, tail=tail, lines=["line one"])

    def get_stats(self, name: str) -> ContainerStats:
        self._maybe_fail()
        return ContainerStats(
            name=name, cpu_percent=1.5, memory_usage_mb=80.0, memory_limit_mb=400.0, memory_percent=20.0
        )


def make_client(reader: FakeReader) -> TestClient:
    settings = Settings(_env_file=None)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=settings, graph=graph, docker_reader=reader))


def test_list_containers() -> None:
    response = make_client(FakeReader()).get(f"{BASE}/containers")
    assert response.status_code == 200
    body = response.json()
    assert [c["name"] for c in body] == ["demo-api"]
    assert body[0]["health"] == "unhealthy"


def test_all_query_parameter_is_passed() -> None:
    reader = FakeReader()
    make_client(reader).get(f"{BASE}/containers?all=true")
    assert reader.last_include_stopped is True


def test_get_one_container() -> None:
    response = make_client(FakeReader()).get(f"{BASE}/containers/demo-api")
    assert response.status_code == 200
    assert response.json()["application_id"] == "demo-api"


def test_unknown_container_returns_404() -> None:
    response = make_client(FakeReader()).get(f"{BASE}/containers/nope")
    assert response.status_code == 404


def test_invalid_container_name_returns_422() -> None:
    response = make_client(FakeReader()).get(f"{BASE}/containers/-bad")
    assert response.status_code == 422


def test_logs_default_tail() -> None:
    reader = FakeReader()
    response = make_client(reader).get(f"{BASE}/containers/demo-api/logs")
    assert response.status_code == 200
    assert response.json()["lines"] == ["line one"]
    assert reader.last_tail == 100


def test_logs_tail_limits_are_enforced() -> None:
    client = make_client(FakeReader())
    assert client.get(f"{BASE}/containers/demo-api/logs?tail=501").status_code == 422
    assert client.get(f"{BASE}/containers/demo-api/logs?tail=0").status_code == 422


def test_stats() -> None:
    response = make_client(FakeReader()).get(f"{BASE}/containers/demo-api/stats")
    assert response.status_code == 200
    assert response.json()["memory_percent"] == 20.0


def test_docker_down_returns_503() -> None:
    reader = FakeReader(error=DockerUnavailableError("down"))
    response = make_client(reader).get(f"{BASE}/containers")
    assert response.status_code == 503