"""API tests for the registry endpoints (real SQLite file in a temporary folder)."""

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import RegistryStoreError
from app.main import create_app
from app.registry.store import SqlRegistryStore
from tests.fakes import RecordingFakeModel

CLUSTERS = "/api/v1/clusters"
APPLICATIONS = "/api/v1/applications"


def cluster_body(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {"id": "kind-local", "name": "Local kind", "kind": "kind"}
    fields.update(overrides)
    return fields


def app_body(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "id": "shop-api",
        "name": "Shop API",
        "environment": "production",
        "cluster_id": "kind-local",
        "namespace": "shop",
        "repository": "acme/shop-api",
        "runtime": "Python / FastAPI",
    }
    fields.update(overrides)
    return fields


class BrokenStore:
    def _fail(self, *args: object, **kwargs: object) -> None:
        raise RegistryStoreError("boom")

    create_cluster = get_cluster = list_clusters = create_application = _fail
    get_application = list_applications = update_application = find_by_repository = _fail

    def close(self) -> None:
        return None


def make_client(store: Any) -> TestClient:
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=Settings(_env_file=None), graph=graph, registry_store=store))


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlRegistryStore]:
    opened = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
    yield opened
    opened.close()


@pytest.fixture
def client(store: SqlRegistryStore) -> TestClient:
    return make_client(store)


def test_register_a_cluster_and_read_it_back(client: TestClient) -> None:
    created = client.post(CLUSTERS, json=cluster_body())
    assert created.status_code == 201
    assert created.json()["id"] == "kind-local" and created.json()["credentials_ref"] is None
    assert client.get(f"{CLUSTERS}/kind-local").json()["name"] == "Local kind"
    assert [c["id"] for c in client.get(CLUSTERS).json()] == ["kind-local"]


def test_cluster_errors(client: TestClient) -> None:
    client.post(CLUSTERS, json=cluster_body())
    assert client.post(CLUSTERS, json=cluster_body()).status_code == 409
    assert client.post(CLUSTERS, json=cluster_body(id="Bad_ID")).status_code == 422
    assert client.post(CLUSTERS, json=cluster_body(credentials_ref="/etc/kubeconfig")).status_code == 422
    assert client.post(CLUSTERS, json={**cluster_body(id="extra-one"), "password": "x"}).status_code == 422
    assert client.get(f"{CLUSTERS}/missing-cluster").status_code == 404
    assert client.get(f"{CLUSTERS}/BAD_ID").status_code == 422


def test_register_an_application_and_read_it_back(client: TestClient) -> None:
    client.post(CLUSTERS, json=cluster_body())
    created = client.post(APPLICATIONS, json=app_body())
    assert created.status_code == 201
    data = created.json()
    assert (data["id"], data["active"], data["cluster_id"]) == ("shop-api", True, "kind-local")
    assert client.get(f"{APPLICATIONS}/shop-api").json()["repository"] == "acme/shop-api"


def test_application_errors(client: TestClient) -> None:
    assert client.post(APPLICATIONS, json=app_body()).status_code == 422  # the cluster is not registered yet
    client.post(CLUSTERS, json=cluster_body())
    assert client.post(APPLICATIONS, json=app_body()).status_code == 201
    assert client.post(APPLICATIONS, json=app_body()).status_code == 409
    assert client.post(APPLICATIONS, json=app_body(id="other-app", namespace="Not_Valid")).status_code == 422
    assert client.post(APPLICATIONS, json=app_body(id="other-app", environment="moon")).status_code == 422
    assert client.post(APPLICATIONS, json={**app_body(id="other-app"), "extra": 1}).status_code == 422
    assert client.get(f"{APPLICATIONS}/nobody").status_code == 404


def test_list_with_filters(client: TestClient) -> None:
    client.post(CLUSTERS, json=cluster_body())
    client.post(APPLICATIONS, json=app_body(id="app-a", environment="staging"))
    client.post(APPLICATIONS, json=app_body(id="app-b", environment="production"))
    client.patch(f"{APPLICATIONS}/app-b", json={"active": False})
    everything = client.get(APPLICATIONS).json()
    assert (everything["total"], [a["id"] for a in everything["items"]]) == (2, ["app-a", "app-b"])
    assert [a["id"] for a in client.get(APPLICATIONS, params={"environment": "production"}).json()["items"]] == ["app-b"]
    assert [a["id"] for a in client.get(APPLICATIONS, params={"active_only": "true"}).json()["items"]] == ["app-a"]
    assert [a["id"] for a in client.get(APPLICATIONS, params={"cluster_id": "kind-local"}).json()["items"]] == ["app-a", "app-b"]
    assert client.get(APPLICATIONS, params={"limit": 0}).status_code == 422
    assert client.get(APPLICATIONS, params={"environment": "moon"}).status_code == 422


def test_update_deactivates_and_clears(client: TestClient) -> None:
    client.post(CLUSTERS, json=cluster_body())
    client.post(APPLICATIONS, json=app_body())
    changed = client.patch(f"{APPLICATIONS}/shop-api", json={"active": False, "repository": None, "name": "Shop API v2"})
    assert changed.status_code == 200
    data = changed.json()
    assert (data["active"], data["repository"], data["name"], data["namespace"]) == (False, None, "Shop API v2", "shop")


def test_update_errors(client: TestClient) -> None:
    client.post(CLUSTERS, json=cluster_body())
    client.post(APPLICATIONS, json=app_body())
    assert client.patch(f"{APPLICATIONS}/shop-api", json={}).status_code == 422
    assert client.patch(f"{APPLICATIONS}/shop-api", json={"name": None}).status_code == 422
    assert client.patch(f"{APPLICATIONS}/shop-api", json={"id": "new-id"}).status_code == 422
    assert client.patch(f"{APPLICATIONS}/shop-api", json={"cluster_id": "ghost-cluster"}).status_code == 422
    assert client.patch(f"{APPLICATIONS}/nobody", json={"name": "Whatever"}).status_code == 404


def test_there_is_no_delete(client: TestClient) -> None:
    client.post(CLUSTERS, json=cluster_body())
    client.post(APPLICATIONS, json=app_body())
    assert client.delete(f"{APPLICATIONS}/shop-api").status_code == 405
    assert client.delete(f"{CLUSTERS}/kind-local").status_code == 405


def test_the_default_registry_contains_the_demo_applications(tmp_path: Path) -> None:
    seeded = SqlRegistryStore(f"sqlite:///{(tmp_path / 'seeded.db').as_posix()}", seed_demo=True)
    try:
        seeded_client = make_client(seeded)
        page = seeded_client.get(APPLICATIONS).json()
        assert [a["id"] for a in page["items"]] == ["demo-api", "demo-web"]
        assert seeded_client.get(f"{CLUSTERS}/kind-local").status_code == 200
    finally:
        seeded.close()


def test_a_broken_database_gives_503(tmp_path: Path) -> None:
    broken = make_client(BrokenStore())
    assert broken.get(APPLICATIONS).status_code == 503
    assert broken.get(f"{APPLICATIONS}/demo-api").status_code == 503
    assert broken.get(CLUSTERS).status_code == 503
    assert broken.post(CLUSTERS, json=cluster_body()).status_code == 503
    assert broken.patch(f"{APPLICATIONS}/demo-api", json={"active": False}).status_code == 503


def test_registry_changes_are_audited_without_free_text(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="opspilot.audit")
    client.post(CLUSTERS, json=cluster_body())
    client.post(APPLICATIONS, json=app_body(name="Secret Name Should Not Appear"))
    client.patch(f"{APPLICATIONS}/shop-api", json={"active": False})
    text = " ".join(record.getMessage() for record in caplog.records)
    assert "cluster_registered" in text and "application_registered" in text and "application_updated" in text
    assert "Secret Name Should Not Appear" not in text