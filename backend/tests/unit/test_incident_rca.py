"""Tests for the automatic root cause analysis (fake cluster, Prometheus and Loki; real SQLite files)."""

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import (
    IncidentStoreError,
    KubernetesUnavailableError,
    LokiUnavailableError,
    PrometheusUnavailableError,
)
from app.incidents.engine import IncidentEngine
from app.incidents.models import IncidentCreate, IncidentUpdate
from app.incidents.rca import IncidentAnalyzer
from app.incidents.store import SqlIncidentStore
from app.integrations.cluster_readers import ClusterReaders
from app.main import create_app
from app.registry.models import ApplicationCreate, ClusterCreate
from app.registry.store import SqlRegistryStore
from tests.fakes import RecordingFakeModel
from tests.prom_fakes import FakePrometheus
from tests.unit.test_evidence import FakeK8s, RoutedLoki, full_setup
from tests.unit.test_incident_engine import make_event

MISSING = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[SqlRegistryStore]:
    opened = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
    opened.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
    opened.create_cluster(ClusterCreate(id="lost-cluster", name="No kubeconfig", credentials_ref="lost"))
    opened.create_application(
        ApplicationCreate(id="demo-api", name="Demo API", environment="staging", cluster_id="kind-local", namespace="demo")
    )
    opened.create_application(
        ApplicationCreate(id="lost-app", name="Lost app", environment="staging", cluster_id="lost-cluster", namespace="demo")
    )
    yield opened
    opened.close()


@pytest.fixture
def incidents(tmp_path: Path) -> Iterator[SqlIncidentStore]:
    opened = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
    yield opened
    opened.close()


def make_analyzer(
    registry: SqlRegistryStore,
    incidents: Any,
    k8s: Any = None,
    prometheus: Any = None,
    loki: Any = None,
    clock: Any = None,
    **kwargs: Any,
) -> IncidentAnalyzer:
    default_k8s, default_prometheus, default_loki = full_setup()
    readers = ClusterReaders(registry, k8s or default_k8s, {}, lambda path: k8s or default_k8s)  # type: ignore[arg-type]
    extra: dict[str, Any] = {"clock": clock} if clock is not None else {}
    return IncidentAnalyzer(
        incidents,
        registry,
        readers,
        prometheus or default_prometheus,
        loki or default_loki,
        since_minutes=30,
        min_interval_seconds=60,
        max_auto=kwargs.pop("max_auto", 20),
        **extra,
    )


def new_incident(store: SqlIncidentStore, application_id: str = "demo-api", **overrides: Any) -> str:
    fields: dict[str, Any] = {
        "title": "demo-api keeps restarting",
        "application_id": application_id,
        "environment": "staging",
        "namespace": "demo",
        "signature_ids": ["oom_killed"],
    }
    fields.update(overrides)
    return store.create(IncidentCreate(**fields)).id


def test_the_analysis_finds_the_cause_and_keeps_the_plan(registry: SqlRegistryStore, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents)
    result = make_analyzer(registry, incidents).analyze(incident_id)
    assert result is not None
    assert (result.status, result.root_cause_id, result.confidence, result.trigger) == ("problem_found", "oom_killed", "high", "manual")
    assert result.diagnosis is not None
    plan = result.diagnosis["remediation"]
    assert plan and all("requires_approval" in step for step in plan)
    assert any(step["kind"] == "change" and step["requires_approval"] for step in plan)
    incident = incidents.get(incident_id)
    assert incident is not None and incident.root_cause is not None and "memory" in incident.root_cause.lower()
    assert incident.status == "open"  # analysing never changes the status


def test_the_incident_is_not_listed_as_similar_to_itself(registry: SqlRegistryStore, incidents: SqlIncidentStore) -> None:
    past = new_incident(incidents, title="demo-api OOM last week")
    incidents.update(past, IncidentUpdate(status="resolved", resolution="Raised the memory limit"))  # type: ignore[arg-type]
    current = new_incident(incidents)
    result = make_analyzer(registry, incidents).analyze(current)
    assert result is not None and result.diagnosis is not None
    ids = [item["incident"]["id"] for item in result.diagnosis["similar_incidents"]]
    assert current not in ids and past in ids


def test_an_analysis_that_cannot_read_anything_is_no_data(registry: SqlRegistryStore, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents)
    analyzer = make_analyzer(
        registry,
        incidents,
        k8s=FakeK8s(error=KubernetesUnavailableError("down")),
        prometheus=FakePrometheus(error=PrometheusUnavailableError("down")),
        loki=RoutedLoki([], [], error=LokiUnavailableError("down")),
    )
    result = analyzer.analyze(incident_id)
    assert result is not None and result.status == "no_data" and result.root_cause_id is None
    incident = incidents.get(incident_id)
    assert incident is not None and incident.root_cause is None


def test_a_cluster_without_kubeconfig_is_kept_as_a_failed_analysis(registry: SqlRegistryStore, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents, application_id="lost-app")
    result = make_analyzer(registry, incidents).analyze(incident_id)
    assert result is not None and (result.status, result.error) == ("failed", "cluster_not_configured")


def test_an_application_that_is_not_registered_is_kept_as_a_failed_analysis(registry: SqlRegistryStore, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents, application_id="ghost-app")
    result = make_analyzer(registry, incidents).analyze(incident_id)
    assert result is not None and (result.status, result.error) == ("failed", "application_not_registered")


def test_an_unknown_incident_gives_none(registry: SqlRegistryStore, incidents: SqlIncidentStore) -> None:
    assert make_analyzer(registry, incidents).analyze(MISSING) is None
    assert make_analyzer(registry, incidents).analyze_automatically(MISSING) is None


def test_the_automatic_analysis_is_limited_in_time_and_in_number(registry: SqlRegistryStore, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents)
    now = [datetime.now(timezone.utc)]
    analyzer = make_analyzer(registry, incidents, clock=lambda: now[0], max_auto=2)
    first = analyzer.analyze_automatically(incident_id)
    assert first is not None and first.trigger == "auto"
    assert analyzer.analyze_automatically(incident_id) is None  # too soon
    now[0] = now[0] + timedelta(seconds=120)
    assert analyzer.analyze_automatically(incident_id) is not None
    now[0] = now[0] + timedelta(seconds=240)
    assert analyzer.analyze_automatically(incident_id) is None  # the limit of 2 is reached
    assert analyzer.analyze(incident_id) is not None  # a person can always ask again
    assert len(incidents.list_analyses(incident_id) or []) == 3


def test_the_automatic_analysis_never_raises(registry: SqlRegistryStore) -> None:
    class BrokenIncidents:
        def list_analyses(self, incident_id: str, limit: int = 10) -> None:
            raise IncidentStoreError("boom")

    analyzer = make_analyzer(registry, BrokenIncidents())
    assert analyzer.analyze_automatically(MISSING) is None


def crash_loop_event() -> Any:
    return make_event(
        "k8s.crash_loop_back_off",
        application_id="demo-api",
        namespace="demo",
        pod="demo-api-abc",
        container="api",
        restart_count=7,
        reason="CrashLoopBackOff",
    )


def oom_event() -> Any:
    return make_event(
        "k8s.container_oom_killed",
        application_id="demo-api",
        namespace="demo",
        pod="demo-api-abc",
        container="api",
        restart_count=7,
        exit_code=137,
    )


def test_the_engine_analyses_a_new_incident_and_a_new_problem_but_not_a_repeat(
    registry: SqlRegistryStore, incidents: SqlIncidentStore
) -> None:
    now = [datetime.now(timezone.utc)]
    analyzer = make_analyzer(registry, incidents, clock=lambda: now[0])
    engine = IncidentEngine(incidents, registry, window_seconds=900, analyzer=analyzer)

    opened = engine.handle(crash_loop_event())
    assert opened.action == "opened" and opened.incident_id is not None
    assert len(incidents.list_analyses(opened.incident_id) or []) == 1

    repeat = engine.handle(crash_loop_event())
    assert repeat.action == "correlated"
    assert len(incidents.list_analyses(opened.incident_id) or []) == 1  # the same problem again: no new analysis

    now[0] = now[0] + timedelta(seconds=120)
    cause = engine.handle(oom_event())
    assert cause.action == "correlated" and cause.incident_id == opened.incident_id
    assert len(incidents.list_analyses(opened.incident_id) or []) == 2  # a new problem: analysed again


def test_an_analysis_problem_never_stops_the_event(registry: SqlRegistryStore, incidents: SqlIncidentStore) -> None:
    class ExplodingAnalyzer:
        def analyze_automatically(self, incident_id: str) -> None:
            raise RuntimeError("boom")

    engine = IncidentEngine(incidents, registry, window_seconds=900, analyzer=ExplodingAnalyzer())
    assert engine.handle(crash_loop_event()).action == "opened"


def make_client(analyzer: IncidentAnalyzer, incidents: SqlIncidentStore, registry: SqlRegistryStore) -> TestClient:
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(
        create_app(
            settings=Settings(_env_file=None),
            graph=graph,
            incident_store=incidents,
            registry_store=registry,
            incident_analyzer=analyzer,
        )
    )


def test_the_api_runs_and_lists_analyses(registry: SqlRegistryStore, incidents: SqlIncidentStore) -> None:
    client = make_client(make_analyzer(registry, incidents), incidents, registry)
    incident_id = new_incident(incidents)
    response = client.post(f"/api/v1/incidents/{incident_id}/analyze")
    assert response.status_code == 201
    body = response.json()
    assert (body["status"], body["root_cause_id"], body["trigger"]) == ("problem_found", "oom_killed", "manual")
    assert body["diagnosis"]["remediation"]
    listed = client.get(f"/api/v1/incidents/{incident_id}/analyses").json()
    assert [item["id"] for item in listed] == [body["id"]]
    assert client.get(f"/api/v1/incidents/{incident_id}").json()["root_cause"] is not None


def test_the_api_errors(registry: SqlRegistryStore, incidents: SqlIncidentStore) -> None:
    client = make_client(make_analyzer(registry, incidents), incidents, registry)
    assert client.post(f"/api/v1/incidents/{MISSING}/analyze").status_code == 404
    assert client.get(f"/api/v1/incidents/{MISSING}/analyses").status_code == 404
    assert client.post("/api/v1/incidents/not-an-id/analyze").status_code == 422
    incident_id = new_incident(incidents)
    assert client.get(f"/api/v1/incidents/{incident_id}/analyses?limit=0").status_code == 422
    assert client.get(f"/api/v1/incidents/{incident_id}/analyses").json() == []