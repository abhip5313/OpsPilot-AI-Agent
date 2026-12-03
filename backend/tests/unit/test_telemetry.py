"""Tests for OpenTelemetry tracing (in-memory exporter, fake readers, no network)."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import ValidationError

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import PrometheusUnavailableError
from app.core.telemetry import strip_query, traced
from app.main import create_app
from tests.fakes import RecordingFakeModel
from tests.loki_fakes import FakeLoki
from tests.prom_fakes import FakePrometheus
from tests.unit.test_evidence import FakeK8s, full_setup

Factory = Callable[..., tuple[TestClient, InMemorySpanExporter, FastAPI]]


@pytest.fixture
def make() -> Iterator[Factory]:
    apps: list[FastAPI] = []

    def factory(loki: Any = None, k8s: Any = None, prometheus: Any = None, **settings: Any) -> Any:
        exporter = InMemorySpanExporter()
        graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
        app = create_app(
            settings=Settings(_env_file=None, otel_enabled=True, **settings),
            graph=graph,
            loki_reader=loki or FakeLoki(applications=["demo-api"]),
            k8s_reader=k8s or FakeK8s(),
            prometheus_reader=prometheus or FakePrometheus(),
            span_exporter=exporter,
        )
        apps.append(app)
        return TestClient(app), exporter, app

    yield factory
    for app in apps:
        if app.state.telemetry is not None:
            app.state.telemetry.shutdown()


def spans_by_name(exporter: InMemorySpanExporter) -> dict[str, Any]:
    return {span.name: span for span in exporter.get_finished_spans()}


def test_tracing_is_off_by_default() -> None:
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    app = create_app(settings=Settings(_env_file=None), graph=graph, loki_reader=FakeLoki(applications=["x"]))
    assert app.state.telemetry is None
    assert TestClient(app).get("/api/v1/logs/applications").status_code == 200


def test_request_creates_a_server_span(make: Factory) -> None:
    client, exporter, _ = make()
    assert client.get("/api/v1/logs/applications").status_code == 200
    span = spans_by_name(exporter)["GET /api/v1/logs/applications"]
    assert span.attributes["http.route"] == "/api/v1/logs/applications"
    assert span.attributes["http.status_code"] == 200
    assert span.resource.attributes["service.name"] == "opspilot-ai"


def test_health_is_not_traced(make: Factory) -> None:
    client, exporter, _ = make()
    assert client.get("/health").status_code == 200
    assert len(exporter.get_finished_spans()) == 0


def test_query_strings_never_reach_the_exporter(make: Factory) -> None:
    client, exporter, _ = make()
    client.get("/api/v1/logs/search", params={"namespace": "demo", "contains": "secretword"})
    span = spans_by_name(exporter)["GET /api/v1/logs/search"]
    assert span.attributes["http.route"] == "/api/v1/logs/search"
    for value in span.attributes.values():
        assert "secretword" not in str(value)
        assert "?" not in str(value)


def test_evidence_collection_has_one_span_per_source(make: Factory) -> None:
    k8s, prometheus, loki = full_setup()
    client, exporter, _ = make(loki=loki, k8s=k8s, prometheus=prometheus)
    response = client.get("/api/v1/evidence/bundle", params={"namespace": "demo", "application": "demo-api"})
    assert response.status_code == 200

    spans = spans_by_name(exporter)
    server = spans["GET /api/v1/evidence/bundle"]
    root = spans["evidence.collect"]
    assert root.attributes["namespace"] == "demo"
    assert root.attributes["application"] == "demo-api"
    assert root.attributes["evidence.sources"] == "kubernetes,metrics,events,logs"
    assert root.attributes["evidence.findings"] > 0
    assert root.context.trace_id == server.context.trace_id
    for name in ("evidence.kubernetes", "evidence.metrics", "evidence.events", "evidence.logs"):
        assert spans[name].parent.span_id == root.context.span_id
        assert spans[name].status.status_code.name == "UNSET"


def test_a_failed_source_marks_its_span_as_error(make: Factory) -> None:
    k8s, _, loki = full_setup()
    client, exporter, _ = make(
        loki=loki, k8s=k8s, prometheus=FakePrometheus(error=PrometheusUnavailableError("down"))
    )
    client.get("/api/v1/evidence/bundle", params={"namespace": "demo", "application": "demo-api"})
    spans = spans_by_name(exporter)
    assert spans["evidence.metrics"].status.status_code.name == "ERROR"
    assert spans["evidence.kubernetes"].status.status_code.name == "UNSET"
    assert spans["evidence.collect"].attributes["evidence.sources"] == "kubernetes,events,logs"


def test_sample_ratio_zero_exports_nothing(make: Factory) -> None:
    client, exporter, _ = make(otel_sample_ratio=0.0)
    client.get("/api/v1/logs/applications")
    assert len(exporter.get_finished_spans()) == 0


def test_shutdown_twice_is_safe_and_spans_become_no_ops(make: Factory) -> None:
    _, _, app = make()
    app.state.telemetry.shutdown()
    app.state.telemetry.shutdown()
    with traced("after-shutdown") as span:
        span.set_attribute("x", 1)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://loki/api?query=a", "http://loki/api"),
        ("/x?a=1&b=2", "/x"),
        ("/plain", "/plain"),
        ("", ""),
    ],
)
def test_strip_query(url: str, expected: str) -> None:
    assert strip_query(url) == expected


def test_settings_defaults_and_validation() -> None:
    settings = Settings(_env_file=None)
    assert settings.otel_enabled is False
    assert settings.otel_service_name == "opspilot-ai"
    assert settings.otel_exporter_otlp_endpoint == "http://127.0.0.1:4318"
    assert settings.otel_sample_ratio == 1.0
    with pytest.raises(ValidationError):
        Settings(_env_file=None, otel_sample_ratio=1.5)