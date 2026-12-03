"""Tests for the evidence bundle (collector and API) with fake readers."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import KubernetesUnavailableError, LokiUnavailableError, PrometheusUnavailableError
from app.evidence.collector import collect_evidence
from app.integrations.k8s_models import ContainerStatusInfo, PodInfo
from app.integrations.loki_models import LogEntry
from app.main import create_app
from tests.fakes import RecordingFakeModel
from tests.loki_fakes import entry
from tests.prom_fakes import FakePrometheus, oom_scenario

URL = "/api/v1/evidence/bundle"

POD = PodInfo(
    name="demo-api-abc",
    namespace="demo",
    application_id="demo-api",
    phase="Running",
    status_summary="CrashLoopBackOff",
    ready=False,
    restart_count=7,
    containers=[
        ContainerStatusInfo(
            name="api",
            ready=False,
            restart_count=7,
            state="waiting",
            reason="CrashLoopBackOff",
            last_termination_reason="OOMKilled",
            last_exit_code=137,
        )
    ],
)

BACKOFF = LogEntry(
    timestamp="2026-12-03T05:54:26+00:00",
    namespace="demo",
    line='name=demo-api-abc kind=Pod reason=BackOff type=Warning count=57 msg="Back-off restarting failed container"',
)


class FakeK8s:
    def __init__(self, pods: list[PodInfo] | None = None, error: Exception | None = None) -> None:
        self.pods = pods if pods is not None else [POD]
        self.error = error
        self.calls: list[Any] = []

    def list_pods(self, namespace: str | None = None, application_id: str | None = None) -> list[PodInfo]:
        if self.error is not None:
            raise self.error
        self.calls.append((namespace, application_id))
        return list(self.pods)


class RoutedLoki:
    """Returns event lines for the event-handler query and log lines for every other query."""

    def __init__(self, events: list[LogEntry], logs: list[LogEntry], error: Exception | None = None) -> None:
        self.events = events
        self.logs = logs
        self.error = error
        self.calls: list[str] = []

    def query_logs(self, logql: str, limit: int, since_seconds: int) -> list[LogEntry]:
        if self.error is not None:
            raise self.error
        self.calls.append(logql)
        return list(self.events if "eventhandler" in logql else self.logs)

    def label_values(self, label: str) -> list[str]:
        return []


def full_setup() -> tuple[FakeK8s, FakePrometheus, RoutedLoki]:
    logs = [entry("ERROR: out of memory"), entry("ok"), entry("ok")]
    return FakeK8s(), FakePrometheus(data=oom_scenario()), RoutedLoki([BACKOFF], logs)


def test_full_bundle_has_all_sources_and_tagged_findings() -> None:
    k8s, prometheus, loki = full_setup()
    bundle = collect_evidence(k8s, prometheus, loki, "demo", "demo-api")

    assert bundle.available_sources == ["kubernetes", "metrics", "events", "logs"]
    assert bundle.warnings == []
    assert k8s.calls == [("demo", "demo-api")]
    text = "\n".join(bundle.findings)
    assert "kubernetes: pod demo-api-abc is CrashLoopBackOff (7 restarts)" in text
    assert "kubernetes: demo-api-abc/api last terminated: OOMKilled, exit code 137" in text
    assert "metrics: demo-api-abc/api: last terminated with OOMKilled" in text
    assert "events: BackOff on demo-api-abc seen 57 times: Back-off restarting failed container" in text
    assert "logs: 1 of 3 lines look like errors" in text


def test_metrics_are_limited_to_the_application() -> None:
    k8s, prometheus, loki = full_setup()
    bundle = collect_evidence(k8s, prometheus, loki, "demo", "demo-api")
    assert bundle.metrics is not None
    assert [c.pod for c in bundle.metrics.containers] == ["demo-api-abc"]
    assert [d.name for d in bundle.metrics.deployments] == ["demo-api"]
    assert not any("demo-web" in finding for finding in bundle.findings)


def test_loki_queries_use_the_application() -> None:
    k8s, prometheus, loki = full_setup()
    collect_evidence(k8s, prometheus, loki, "demo", "demo-api", since_seconds=3600)
    assert any('namespace="demo",application="demo-api"' in q for q in loki.calls)
    assert any('eventhandler' in q and '|= "demo-api"' in q for q in loki.calls)


def test_one_failing_source_gives_a_partial_bundle() -> None:
    k8s, _, loki = full_setup()
    prometheus = FakePrometheus(error=PrometheusUnavailableError("down"))
    bundle = collect_evidence(k8s, prometheus, loki, "demo", "demo-api")
    assert bundle.metrics is None
    assert bundle.available_sources == ["kubernetes", "events", "logs"]
    assert bundle.warnings == ["metrics: not available"]
    assert any(f.startswith("events:") for f in bundle.findings)


def test_all_sources_failing_gives_an_empty_bundle_with_warnings() -> None:
    bundle = collect_evidence(
        FakeK8s(error=KubernetesUnavailableError("down")),
        FakePrometheus(error=PrometheusUnavailableError("down")),
        RoutedLoki([], [], error=LokiUnavailableError("down")),
        "demo",
        "demo-api",
    )
    assert bundle.available_sources == []
    assert len(bundle.warnings) == 4
    assert bundle.findings == []


def test_no_logs_is_a_finding() -> None:
    bundle = collect_evidence(FakeK8s(pods=[]), FakePrometheus(), RoutedLoki([], []), "demo", "demo-api")
    assert bundle.findings == ["logs: no log lines in the last 30 minutes"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"namespace": 'demo"}', "application": "demo-api"},
        {"namespace": "demo", "application": "a b"},
        {"namespace": "demo", "application": "demo-api", "since_seconds": 59},
        {"namespace": "demo", "application": "demo-api", "since_seconds": 48 * 3600 + 1},
    ],
)
def test_invalid_input_reads_nothing(kwargs: dict[str, Any]) -> None:
    k8s, prometheus, loki = full_setup()
    with pytest.raises(ValueError):
        collect_evidence(k8s, prometheus, loki, **kwargs)
    assert k8s.calls == [] and prometheus.queries == [] and loki.calls == []


def make_client(k8s: FakeK8s, prometheus: FakePrometheus, loki: RoutedLoki) -> TestClient:
    settings = Settings(_env_file=None)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    app = create_app(settings=settings, graph=graph, k8s_reader=k8s, prometheus_reader=prometheus, loki_reader=loki)
    return TestClient(app)


def test_api_returns_the_bundle() -> None:
    k8s, prometheus, loki = full_setup()
    response = make_client(k8s, prometheus, loki).get(URL, params={"namespace": "demo", "application": "demo-api"})
    assert response.status_code == 200
    body = response.json()
    assert body["available_sources"] == ["kubernetes", "metrics", "events", "logs"]
    assert body["since_seconds"] == 1800
    assert any("OOMKilled" in finding for finding in body["findings"])


def test_api_requires_namespace_and_application() -> None:
    k8s, prometheus, loki = full_setup()
    client = make_client(k8s, prometheus, loki)
    assert client.get(URL).status_code == 422
    assert client.get(URL, params={"namespace": "demo"}).status_code == 422
    assert client.get(URL, params={"namespace": "demo", "application": 'x"}'}).status_code == 422
    assert client.get(URL, params={"namespace": "demo", "application": "demo-api", "since_minutes": 2881}).status_code == 422
    assert k8s.calls == [] and loki.calls == []


def test_api_is_503_only_when_nothing_is_available() -> None:
    down = make_client(
        FakeK8s(error=KubernetesUnavailableError("down")),
        FakePrometheus(error=PrometheusUnavailableError("down")),
        RoutedLoki([], [], error=LokiUnavailableError("down")),
    )
    assert down.get(URL, params={"namespace": "demo", "application": "demo-api"}).status_code == 503

    k8s, _, loki = full_setup()
    partial = make_client(k8s, FakePrometheus(error=PrometheusUnavailableError("down")), loki)
    response = partial.get(URL, params={"namespace": "demo", "application": "demo-api"})
    assert response.status_code == 200
    assert response.json()["warnings"] == ["metrics: not available"]