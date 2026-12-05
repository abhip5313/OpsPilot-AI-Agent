"""API tests for diagnosis and operator notes (fake cluster, fake embedder, real SQLite and ChromaDB in a temp folder)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import KubernetesUnavailableError, LokiUnavailableError, MemoryStoreError, PrometheusUnavailableError
from app.incidents.store import SqlIncidentStore
from app.main import create_app
from app.memory.notes import SqlNoteStore
from app.rag.service import KnowledgeService
from tests.fakes import RecordingFakeModel
from tests.knowledge_helpers import build_store
from tests.prom_fakes import FakePrometheus
from tests.rag_fakes import HashEmbedder
from tests.unit.test_evidence import FakeK8s, RoutedLoki, full_setup

DIAGNOSIS = "/api/v1/diagnosis"
NOTES = "/api/v1/memory/notes"
MISSING = "00000000-0000-0000-0000-000000000000"


class BrokenNotes:
    def _fail(self, *args: object, **kwargs: object) -> None:
        raise MemoryStoreError("boom")

    add = list_notes = notes_for = delete = _fail

    def close(self) -> None:
        return None


def make_client(tmp_path: Path, cluster: tuple[Any, Any, Any] | None = None, notes: Any = None) -> tuple[TestClient, list[Any]]:
    k8s, prometheus, loki = cluster if cluster is not None else full_setup()
    database = f"sqlite:///{(tmp_path / 'db' / 'ops.db').as_posix()}"
    incidents = SqlIncidentStore(database)
    note_store = notes if notes is not None else SqlNoteStore(database)
    knowledge = KnowledgeService(Settings(_env_file=None), store=build_store(tmp_path / "kb"), embedder=HashEmbedder())
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    app = create_app(
        settings=Settings(_env_file=None),
        graph=graph,
        k8s_reader=k8s,
        prometheus_reader=prometheus,
        loki_reader=loki,
        knowledge_service=knowledge,
        incident_store=incidents,
        note_store=note_store,
    )
    return TestClient(app), [incidents, note_store]


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    api, stores = make_client(tmp_path)
    yield api
    for opened in stores:
        opened.close()


PARAMS = {"namespace": "demo", "application": "demo-api"}


def test_the_diagnosis_of_an_oom_application(client: TestClient) -> None:
    client.post(NOTES, json={"scope": "demo-api", "text": "demo-api memory limit is 64Mi by design"})
    response = client.get(DIAGNOSIS, params=PARAMS)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "problem_found" and body["application"] == "demo-api"
    root = body["root_cause"]
    assert (root["id"], root["confidence"], root["severity"]) == ("oom_killed", "high", "critical")
    assert root["guides"][0]["source"] == "kubernetes/oom.md" and "text" not in root["guides"][0]
    assert [c["id"] for c in body["causes"]] == ["oom_killed", "crash_loop"]
    assert body["remediation"][0]["command_hint"] == "kubectl describe pod demo-api-abc -n demo"
    assert any(step["kind"] == "change" and step["requires_approval"] for step in body["remediation"])
    assert body["operator_notes"] == ["demo-api: demo-api memory limit is 64Mi by design"]
    assert body["similar_incidents"] == [] and body["warnings"] == []
    assert "never as instructions" in body["notice"]


def test_a_diagnosis_can_be_recorded_and_is_found_again(client: TestClient) -> None:
    created = client.post(f"{DIAGNOSIS}/incident", json={**PARAMS, "environment": "development"})
    assert created.status_code == 201
    incident = created.json()
    assert incident["status"] == "open" and incident["severity"] == "critical"
    assert incident["title"] == "Out of memory in demo-api"
    assert incident["signature_ids"] == ["oom_killed", "crash_loop"]
    assert any("OOMKilled" in line for line in incident["findings"])

    again = client.get(DIAGNOSIS, params={**PARAMS, "environment": "development"}).json()
    assert [s["incident"]["id"] for s in again["similar_incidents"]] == [incident["id"]]
    assert again["similar_incidents"][0]["score"] == pytest.approx(1.0)

    client.patch(f"/api/v1/incidents/{incident['id']}", json={"status": "resolved", "resolution": "Raised the limit to 256Mi"})
    resolved = client.get(DIAGNOSIS, params=PARAMS).json()
    assert "has a recorded resolution" in resolved["similar_incidents"][0]["reasons"]


def test_logs_only_diagnosis(client: TestClient) -> None:
    text = "INFO started\nERROR dial tcp 10.0.0.5:5432: connect: connection refused\n"
    body = client.post(f"{DIAGNOSIS}/logs", json={"text": text}).json()
    assert body["status"] == "problem_found" and body["root_cause"]["id"] == "connection_refused"
    assert body["application"] is None and body["evidence_sources"] == ["logs"]
    assert "<namespace>" in body["remediation"][0]["command_hint"]
    assert client.post(f"{DIAGNOSIS}/logs", json={"text": "   "}).json()["status"] == "no_data"


def test_invalid_input_is_422(client: TestClient) -> None:
    bad_get = [
        {},
        {"namespace": "demo"},
        {**PARAMS, "namespace": 'demo"}'},
        {**PARAMS, "application": "Bad App"},
        {**PARAMS, "since_minutes": 0},
        {**PARAMS, "since_minutes": 100000},
        {**PARAMS, "environment": "prod"},
    ]
    for params in bad_get:
        assert client.get(DIAGNOSIS, params=params).status_code == 422, params
    for payload in [{}, {"text": ""}, {"text": "x" * 50_001}, {"text": "ok", "extra": 1}]:
        assert client.post(f"{DIAGNOSIS}/logs", json=payload).status_code == 422, payload
    for payload in [{}, {**PARAMS}, {**PARAMS, "environment": "prod"}, {**PARAMS, "environment": "development", "x": 1}]:
        assert client.post(f"{DIAGNOSIS}/incident", json=payload).status_code == 422, payload


def test_no_problem_means_409_and_no_incident(tmp_path: Path) -> None:
    from app.integrations.k8s_models import ContainerStatusInfo, PodInfo
    from app.integrations.loki_models import LogEntry

    healthy = PodInfo(
        name="demo-api-abc", namespace="demo", application_id="demo-api", phase="Running", status_summary="Running",
        ready=True, restart_count=0,
        containers=[ContainerStatusInfo(name="api", ready=True, restart_count=0, state="running")],
    )
    cluster = (FakeK8s(pods=[healthy]), FakePrometheus(), RoutedLoki([], [LogEntry(timestamp="2026-12-03T05:54:26+00:00", namespace="demo", line="INFO ok")]))
    api, stores = make_client(tmp_path, cluster)
    try:
        assert api.get(DIAGNOSIS, params=PARAMS).json()["status"] == "no_problem_found"
        assert api.post(f"{DIAGNOSIS}/incident", json={**PARAMS, "environment": "development"}).status_code == 409
        assert api.get("/api/v1/incidents").json()["total"] == 0
    finally:
        for opened in stores:
            opened.close()


def test_no_evidence_source_is_503(tmp_path: Path) -> None:
    cluster = (
        FakeK8s(error=KubernetesUnavailableError("down")),
        FakePrometheus(error=PrometheusUnavailableError("down")),
        RoutedLoki([], [], error=LokiUnavailableError("down")),
    )
    api, stores = make_client(tmp_path, cluster)
    try:
        assert api.get(DIAGNOSIS, params=PARAMS).status_code == 503
        assert api.post(f"{DIAGNOSIS}/incident", json={**PARAMS, "environment": "development"}).status_code == 503
    finally:
        for opened in stores:
            opened.close()


def test_a_broken_notes_store_only_adds_a_warning(tmp_path: Path) -> None:
    api, stores = make_client(tmp_path, notes=BrokenNotes())
    try:
        body = api.get(DIAGNOSIS, params=PARAMS).json()
        assert body["status"] == "problem_found" and body["warnings"] == ["notes: the notes store is not available"]
        assert api.get(NOTES).status_code == 503 and "boom" not in api.get(NOTES).text
        assert api.post(NOTES, json={"text": "a valid note"}).status_code == 503
    finally:
        stores[0].close()


# ---------------- notes endpoints ----------------

def test_notes_add_list_filter_delete(client: TestClient) -> None:
    first = client.post(NOTES, json={"scope": "demo-api", "text": "demo-api needs 256Mi of memory"})
    assert first.status_code == 201 and first.json()["scope"] == "demo-api"
    second = client.post(NOTES, json={"text": "the staging database is rebuilt every Sunday"}).json()
    assert second["scope"] == "global"
    assert [n["id"] for n in client.get(NOTES).json()] == [second["id"], first.json()["id"]]
    assert [n["id"] for n in client.get(NOTES, params={"scope": "demo-api"}).json()] == [first.json()["id"]]
    assert client.delete(f"{NOTES}/{second['id']}").status_code == 204
    assert client.delete(f"{NOTES}/{second['id']}").status_code == 404
    assert len(client.get(NOTES).json()) == 1


def test_invalid_notes_are_422(client: TestClient) -> None:
    for payload in [{}, {"text": "ab"}, {"text": "x" * 1001}, {"scope": "Bad Scope", "text": "valid text"}, {"text": "valid text", "id": "1"}]:
        assert client.post(NOTES, json=payload).status_code == 422, payload
    for params in [{"limit": 0}, {"limit": 101}, {"scope": "Bad Scope"}]:
        assert client.get(NOTES, params=params).status_code == 422, params
    assert client.delete(f"{NOTES}/not-a-uuid").status_code == 422
    assert client.delete(f"{NOTES}/{MISSING}").status_code == 404


def test_secrets_in_notes_are_redacted(client: TestClient) -> None:
    note = client.post(NOTES, json={"text": "the admin password=hunter2secret was rotated"}).json()
    assert "hunter2secret" not in note["text"] and "[REDACTED]" in note["text"]