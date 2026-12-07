"""Unit and API tests for the per-cluster readers and the cluster status endpoint."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import ClusterNotConfiguredError, KubernetesUnavailableError
from app.integrations.cluster_readers import ClusterReaders
from app.integrations.k8s_models import NamespaceInfo
from app.main import create_app
from app.registry.models import ClusterCreate
from app.registry.store import SqlRegistryStore
from tests.fakes import RecordingFakeModel

STATUS = "/api/v1/clusters/{}/status"


class FakeK8s:
    def __init__(self, namespaces: int = 2, error: Exception | None = None) -> None:
        self.namespaces = namespaces
        self.error = error

    def list_namespaces(self) -> list[NamespaceInfo]:
        if self.error is not None:
            raise self.error
        return [NamespaceInfo(name=f"ns-{i}", status="Active") for i in range(self.namespaces)]


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[SqlRegistryStore]:
    opened = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
    opened.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
    opened.create_cluster(ClusterCreate(id="explicit-default", name="Explicit", credentials_ref="default"))
    opened.create_cluster(ClusterCreate(id="mini-cluster", name="Minikube", kind="minikube", credentials_ref="mini"))
    opened.create_cluster(ClusterCreate(id="lost-cluster", name="No kubeconfig", credentials_ref="lost"))
    yield opened
    opened.close()


def make_readers(registry: SqlRegistryStore, default: FakeK8s, created: list[str]) -> ClusterReaders:
    def factory(path: str) -> FakeK8s:
        created.append(path)
        return FakeK8s(namespaces=5)

    return ClusterReaders(registry, default, {"mini": "C:/secrets/minikube.yaml"}, factory)  # type: ignore[arg-type]


def test_clusters_without_a_reference_use_the_default_reader(registry: SqlRegistryStore) -> None:
    default = FakeK8s()
    readers = make_readers(registry, default, [])
    assert readers.for_cluster("kind-local") is default
    assert readers.for_cluster("explicit-default") is default


def test_a_named_kubeconfig_gets_its_own_reader_which_is_kept(registry: SqlRegistryStore) -> None:
    created: list[str] = []
    readers = make_readers(registry, FakeK8s(), created)
    first = readers.for_cluster("mini-cluster")
    assert readers.for_cluster("mini-cluster") is first
    assert created == ["C:/secrets/minikube.yaml"]


def test_unknown_clusters_and_missing_kubeconfigs_are_errors(registry: SqlRegistryStore) -> None:
    readers = make_readers(registry, FakeK8s(), [])
    with pytest.raises(ClusterNotConfiguredError, match="not registered"):
        readers.for_cluster("ghost-cluster")
    with pytest.raises(ClusterNotConfiguredError, match="no kubeconfig"):
        readers.for_cluster("lost-cluster")


def make_client(registry: SqlRegistryStore, readers: ClusterReaders) -> TestClient:
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(
        create_app(settings=Settings(_env_file=None), graph=graph, registry_store=registry, cluster_readers=readers)
    )


def test_status_of_a_reachable_cluster(registry: SqlRegistryStore) -> None:
    client = make_client(registry, make_readers(registry, FakeK8s(namespaces=3), []))
    body = client.get(STATUS.format("kind-local")).json()
    assert (body["cluster_id"], body["reachable"], body["namespaces"], body["detail"]) == ("kind-local", True, 3, None)
    assert client.get(STATUS.format("mini-cluster")).json()["namespaces"] == 5


def test_status_of_a_cluster_without_kubeconfig(registry: SqlRegistryStore) -> None:
    client = make_client(registry, make_readers(registry, FakeK8s(), []))
    body = client.get(STATUS.format("lost-cluster")).json()
    assert body["reachable"] is False and body["namespaces"] is None and "kubeconfig" in body["detail"]


def test_status_of_an_unreachable_cluster_hides_the_error_details(registry: SqlRegistryStore) -> None:
    broken = FakeK8s(error=KubernetesUnavailableError("connection refused at 10.0.0.5 token=abc"))
    client = make_client(registry, make_readers(registry, broken, []))
    response = client.get(STATUS.format("kind-local"))
    assert response.status_code == 200
    body = response.json()
    assert body["reachable"] is False and "10.0.0.5" not in response.text and "token" not in response.text


def test_status_errors(registry: SqlRegistryStore) -> None:
    client = make_client(registry, make_readers(registry, FakeK8s(), []))
    assert client.get(STATUS.format("ghost-cluster")).status_code == 404
    assert client.get(STATUS.format("BAD_ID")).status_code == 422