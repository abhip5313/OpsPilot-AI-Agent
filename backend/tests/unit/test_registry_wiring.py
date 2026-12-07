"""Events, collectors, webhook and CI/CD status take their applications from the registry."""

import hashlib
import hmac
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.collectors.docker_collector import DockerEventCollector
from app.core.config import Settings
from app.core.exceptions import RegistryStoreError
from app.events.docker_events import docker_event_to_ops_event
from app.events.github import UnknownApplicationError, parse_github_event
from app.events.k8s_events import pod_info_to_events
from app.events.sink import InMemoryEventSink
from app.main import create_app
from app.registry.models import ApplicationCreate, ClusterCreate
from app.registry.store import SqlRegistryStore
from tests.fakes import RecordingFakeModel
from tests.github_fakes import FakeGitHub, run
from tests.unit.test_k8s_events import OOM_TIME, UID, make_container, make_pod

SECRET = "test-secret"
WEBHOOK = "/api/v1/webhooks/github"
CICD = "/api/v1/cicd/applications"

PUSH: dict[str, Any] = {
    "ref": "refs/heads/main",
    "after": "abc123",
    "repository": {"full_name": "acme/shop-api"},
    "head_commit": {"id": "abc123", "message": "fix cache"},
    "pusher": {"name": "dev"},
}


def make_app(**overrides: Any) -> ApplicationCreate:
    fields: dict[str, Any] = {
        "id": "shop-api",
        "name": "Shop API",
        "environment": "production",
        "cluster_id": "kind-local",
        "namespace": "shop",
        "repository": "acme/shop-api",
    }
    fields.update(overrides)
    return ApplicationCreate(**fields)


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[SqlRegistryStore]:
    opened = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
    opened.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
    opened.create_cluster(ClusterCreate(id="second-cluster", name="Second"))
    opened.create_application(make_app())
    yield opened
    opened.close()


class BrokenRegistry:
    def _fail(self, *args: object, **kwargs: object) -> None:
        raise RegistryStoreError("boom")

    create_cluster = get_cluster = list_clusters = create_application = _fail
    get_application = list_applications = update_application = find_by_repository = _fail

    def close(self) -> None:
        return None


def make_client(registry: Any, github: FakeGitHub | None = None) -> TestClient:
    settings = Settings(_env_file=None, github_webhook_secret=SECRET)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=settings, graph=graph, registry_store=registry, github_reader=github))


def post_push(client: TestClient, payload: dict[str, Any], delivery: str = "delivery-1") -> Any:
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-GitHub-Event": "push",
        "X-GitHub-Delivery": delivery,
        "X-Hub-Signature-256": signature,
    }
    return client.post(WEBHOOK, content=body, headers=headers)


# ---- GitHub events ----


def test_a_github_event_is_attributed_through_the_registry(registry: SqlRegistryStore) -> None:
    event = parse_github_event("push", "d-1", PUSH, registry)
    assert (event.application_id, event.environment) == ("shop-api", "production")


def test_a_repository_that_is_only_in_the_sample_data_is_unknown_with_a_registry(registry: SqlRegistryStore) -> None:
    payload = {**PUSH, "repository": {"full_name": "example/demo-api"}}
    with pytest.raises(UnknownApplicationError):
        parse_github_event("push", "d-2", payload, registry)


# ---- Kubernetes pod events ----


def crashing_pod(application_id: str = "shop-api") -> Any:
    container = make_container(
        restarts=5, state="waiting", reason="CrashLoopBackOff", last_reason="OOMKilled", last_exit=137, last_at=OOM_TIME
    )
    return make_pod([container], application_id=application_id)


def test_pod_events_use_the_registered_environment(registry: SqlRegistryStore) -> None:
    events = pod_info_to_events(crashing_pod(), UID, registry)
    assert events and {e.application_id for e in events} == {"shop-api"}
    assert {e.environment for e in events} == {"production"}


def test_pod_events_of_another_cluster_or_of_an_unregistered_application_are_ignored(registry: SqlRegistryStore) -> None:
    assert pod_info_to_events(crashing_pod(), UID, registry, cluster_id="second-cluster") == []
    assert pod_info_to_events(crashing_pod(), UID, registry, cluster_id="kind-local") != []
    assert pod_info_to_events(crashing_pod("demo-api"), UID, registry) == []


# ---- Docker events ----


def docker_raw(application: str) -> dict[str, Any]:
    attributes = {"name": "shop-1", "image": "alpine", "opspilot.application": application, "exitCode": "3"}
    return {
        "Type": "container",
        "Action": "die",
        "Actor": {"ID": "abcdef1234567890" * 4, "Attributes": attributes},
        "time": 100,
        "timeNano": 100 * 1_000_000_000,
    }


def test_docker_events_use_the_registry(registry: SqlRegistryStore) -> None:
    event = docker_event_to_ops_event(docker_raw("shop-api"), registry)
    assert event is not None and (event.application_id, event.environment) == ("shop-api", "production")
    assert docker_event_to_ops_event(docker_raw("demo-api"), registry) is None


def test_the_docker_collector_stores_only_registered_applications(registry: SqlRegistryStore) -> None:
    sink = InMemoryEventSink()
    collector = DockerEventCollector(lambda since: iter(()), sink, registry=registry)
    assert collector.handle(docker_raw("shop-api")) is True
    assert collector.handle(docker_raw("demo-api")) is False
    assert [e.application_id for e in sink.recent()] == ["shop-api"]


# ---- webhook ----


def test_the_webhook_accepts_an_application_that_was_registered_through_the_registry(registry: SqlRegistryStore) -> None:
    response = post_push(make_client(registry), PUSH)
    assert response.status_code == 202 and response.json()["status"] == "accepted"


def test_the_webhook_ignores_a_repository_that_is_not_registered(registry: SqlRegistryStore) -> None:
    payload = {**PUSH, "repository": {"full_name": "example/demo-api"}}
    response = post_push(make_client(registry), payload, "delivery-2")
    assert response.status_code == 202 and response.json()["status"] == "ignored"


def test_the_webhook_answers_503_when_the_registry_is_down() -> None:
    assert post_push(make_client(BrokenRegistry()), PUSH, "delivery-3").status_code == 503


# ---- CI/CD ----


def test_cicd_finds_the_repository_in_the_registry(registry: SqlRegistryStore) -> None:
    github = FakeGitHub(runs=[run(1, "CI", "success")])
    client = make_client(registry, github)
    response = client.get(f"{CICD}/shop-api/runs")
    assert response.status_code == 200
    assert response.json()["repository"] == "acme/shop-api" and response.json()["environment"] == "production"
    assert github.calls[0]["repository"] == "acme/shop-api"


def test_cicd_rejects_unknown_applications_and_applications_without_a_repository(registry: SqlRegistryStore) -> None:
    registry.create_application(make_app(id="no-repo-app", repository=None))
    client = make_client(registry, FakeGitHub())
    assert client.get(f"{CICD}/demo-api/runs").status_code == 404  # only in the old sample data
    assert client.get(f"{CICD}/no-repo-app/runs").status_code == 404
    assert client.get(f"{CICD}/shop-api/runs/1/jobs").status_code == 200


def test_cicd_answers_503_when_the_registry_is_down() -> None:
    client = make_client(BrokenRegistry(), FakeGitHub())
    assert client.get(f"{CICD}/shop-api/runs").status_code == 503