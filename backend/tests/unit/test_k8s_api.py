"""API tests for the read-only Kubernetes endpoints (fake reader, no cluster needed)."""

from typing import Any

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import (
    KubernetesForbiddenError,
    KubernetesNotFoundError,
    KubernetesRequestError,
    KubernetesUnavailableError,
)
from app.integrations.k8s_models import (
    ContainerStatusInfo,
    DeploymentInfo,
    K8sEventInfo,
    NamespaceInfo,
    PodInfo,
    PodLogs,
)
from app.main import create_app
from tests.fakes import RecordingFakeModel

BASE = "/api/v1/k8s"

POD = PodInfo(
    name="demo-api-1",
    namespace="demo",
    application_id="demo-api",
    phase="Running",
    status_summary="CrashLoopBackOff",
    ready=False,
    restart_count=4,
    node="local-control-plane",
    containers=[
        ContainerStatusInfo(
            name="api",
            ready=False,
            restart_count=4,
            state="waiting",
            reason="CrashLoopBackOff",
            last_termination_reason="OOMKilled",
            last_exit_code=137,
        )
    ],
)


class FakeReader:
    def __init__(self, error: Exception | None = None) -> None:
        self._error = error
        self.last: dict[str, Any] = {}

    def _maybe_fail(self) -> None:
        if self._error is not None:
            raise self._error

    def list_namespaces(self) -> list[NamespaceInfo]:
        self._maybe_fail()
        return [NamespaceInfo(name="demo", status="Active")]

    def list_pods(self, namespace: str | None = None, application_id: str | None = None) -> list[PodInfo]:
        self._maybe_fail()
        self.last["pods"] = (namespace, application_id)
        return [POD]

    def get_pod(self, namespace: str, name: str) -> PodInfo:
        self._maybe_fail()
        if name != "demo-api-1":
            raise KubernetesNotFoundError(name)
        return POD

    def get_pod_logs(
        self, namespace: str, name: str, tail: int = 100, previous: bool = False, container: str | None = None
    ) -> PodLogs:
        self._maybe_fail()
        self.last["logs"] = (tail, previous, container)
        return PodLogs(
            namespace=namespace, pod=name, container=container, previous=previous, tail=tail, lines=["line one"]
        )

    def list_deployments(self, namespace: str | None = None) -> list[DeploymentInfo]:
        self._maybe_fail()
        return [
            DeploymentInfo(
                name="demo-api",
                namespace="demo",
                desired_replicas=1,
                ready_replicas=0,
                updated_replicas=1,
                available_replicas=0,
                unavailable_replicas=1,
                healthy=False,
                conditions=["Available=False"],
            )
        ]

    def list_events(self, namespace: str, object_name: str | None = None, limit: int = 50) -> list[K8sEventInfo]:
        self._maybe_fail()
        self.last["events"] = (namespace, object_name, limit)
        return [
            K8sEventInfo(
                type="Warning",
                reason="BackOff",
                message="Back-off restarting failed container",
                object_kind="Pod",
                object_name="demo-api-1",
                count=5,
            )
        ]


def make_client(reader: FakeReader) -> TestClient:
    settings = Settings(_env_file=None)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=settings, graph=graph, k8s_reader=reader))


def test_list_namespaces() -> None:
    response = make_client(FakeReader()).get(f"{BASE}/namespaces")
    assert response.status_code == 200
    assert response.json() == [{"name": "demo", "status": "Active"}]


def test_list_pods_passes_filters() -> None:
    reader = FakeReader()
    response = make_client(reader).get(f"{BASE}/pods?namespace=demo&application=demo-api")
    assert response.status_code == 200
    assert response.json()[0]["status_summary"] == "CrashLoopBackOff"
    assert reader.last["pods"] == ("demo", "demo-api")


def test_get_pod_includes_termination_details() -> None:
    response = make_client(FakeReader()).get(f"{BASE}/namespaces/demo/pods/demo-api-1")
    assert response.status_code == 200
    container = response.json()["containers"][0]
    assert container["last_termination_reason"] == "OOMKilled"
    assert container["last_exit_code"] == 137


def test_unknown_pod_returns_404() -> None:
    response = make_client(FakeReader()).get(f"{BASE}/namespaces/demo/pods/nope")
    assert response.status_code == 404


def test_invalid_namespace_returns_422() -> None:
    response = make_client(FakeReader()).get(f"{BASE}/namespaces/Bad_NS/pods/demo-api-1")
    assert response.status_code == 422


def test_logs_parameters_are_passed() -> None:
    reader = FakeReader()
    response = make_client(reader).get(f"{BASE}/namespaces/demo/pods/demo-api-1/logs?previous=true&container=api&tail=7")
    assert response.status_code == 200
    assert response.json()["lines"] == ["line one"]
    assert reader.last["logs"] == (7, True, "api")


def test_logs_tail_limits_are_enforced() -> None:
    client = make_client(FakeReader())
    assert client.get(f"{BASE}/namespaces/demo/pods/demo-api-1/logs?tail=501").status_code == 422
    assert client.get(f"{BASE}/namespaces/demo/pods/demo-api-1/logs?tail=0").status_code == 422


def test_events_endpoint() -> None:
    reader = FakeReader()
    client = make_client(reader)
    response = client.get(f"{BASE}/namespaces/demo/events?object=demo-api-1&limit=5")
    assert response.status_code == 200
    assert response.json()[0]["reason"] == "BackOff"
    assert reader.last["events"] == ("demo", "demo-api-1", 5)
    assert client.get(f"{BASE}/namespaces/demo/events?limit=0").status_code == 422


def test_deployments_endpoint() -> None:
    response = make_client(FakeReader()).get(f"{BASE}/deployments?namespace=demo")
    assert response.status_code == 200
    assert response.json()[0]["healthy"] is False


def test_cluster_down_returns_503() -> None:
    reader = FakeReader(error=KubernetesUnavailableError("down"))
    assert make_client(reader).get(f"{BASE}/namespaces").status_code == 503


def test_forbidden_returns_502() -> None:
    reader = FakeReader(error=KubernetesForbiddenError("no"))
    assert make_client(reader).get(f"{BASE}/namespaces").status_code == 502


def test_rejected_request_returns_400() -> None:
    reader = FakeReader(error=KubernetesRequestError("bad"))
    assert make_client(reader).get(f"{BASE}/namespaces").status_code == 400