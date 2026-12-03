"""API tests for the read-only metrics endpoints (fake Prometheus)."""

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import PrometheusQueryError, PrometheusUnavailableError
from app.integrations.prometheus_models import TargetInfo
from app.main import create_app
from tests.fakes import RecordingFakeModel
from tests.prom_fakes import FakePrometheus, oom_scenario

BASE = "/api/v1/metrics"


def make_client(reader: FakePrometheus) -> TestClient:
    settings = Settings(_env_file=None)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=settings, graph=graph, prometheus_reader=reader))


def test_targets_endpoint() -> None:
    reader = FakePrometheus(targets=[TargetInfo(job="prometheus", health="up")])
    response = make_client(reader).get(f"{BASE}/targets")
    assert response.status_code == 200
    assert response.json() == [{"job": "prometheus", "health": "up", "last_error": None, "scrape_url": None}]


def test_snapshot_endpoint_returns_the_evidence() -> None:
    response = make_client(FakePrometheus(data=oom_scenario())).get(f"{BASE}/snapshot?namespace=demo")
    assert response.status_code == 200
    body = response.json()
    assert body["namespace"] == "demo"
    assert body["containers"][0]["oom_killed"] is True
    assert any("OOMKilled" in finding for finding in body["findings"])
    assert body["warnings"] == []


def test_snapshot_requires_a_namespace() -> None:
    assert make_client(FakePrometheus()).get(f"{BASE}/snapshot").status_code == 422


def test_snapshot_rejects_an_invalid_namespace() -> None:
    reader = FakePrometheus()
    response = make_client(reader).get(f"{BASE}/snapshot", params={"namespace": 'demo"} or vector(1)'})
    assert response.status_code == 422
    assert reader.queries == []


def test_prometheus_down_is_503() -> None:
    client = make_client(FakePrometheus(error=PrometheusUnavailableError("down")))
    assert client.get(f"{BASE}/targets").status_code == 503
    assert client.get(f"{BASE}/snapshot?namespace=demo").status_code == 503


def test_prometheus_rejecting_the_request_is_502() -> None:
    client = make_client(FakePrometheus(error=PrometheusQueryError("bad")))
    assert client.get(f"{BASE}/targets").status_code == 502