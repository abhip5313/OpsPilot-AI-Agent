"""API tests for the Kubernetes events endpoint (fake Loki)."""

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import LokiQueryError, LokiUnavailableError
from app.integrations.loki_models import LogEntry
from app.main import create_app
from tests.fakes import RecordingFakeModel
from tests.loki_fakes import FakeLoki

URL = "/api/v1/logs/events"
SELECTOR = '{job="integrations/kubernetes/eventhandler",namespace="demo"}'
BACKOFF_LINE = (
    "name=demo-api-1 kind=Pod reason=BackOff type=Warning count=57 "
    'msg="Back-off restarting failed container api"'
)


def make_client(reader: FakeLoki) -> TestClient:
    settings = Settings(_env_file=None)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=settings, graph=graph, loki_reader=reader))


def test_events_are_parsed_and_the_query_is_returned() -> None:
    entry = LogEntry(timestamp="2026-12-03T05:54:26+00:00", namespace="demo", line=BACKOFF_LINE)
    reader = FakeLoki(entries=[entry])
    response = make_client(reader).get(
        URL, params={"namespace": "demo", "application": "demo-api", "warnings_only": "true", "since_minutes": 120}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == SELECTOR + ' |= "demo-api" |= "type=Warning"'
    assert (body["count"], body["warning_count"]) == (1, 1)
    event = body["entries"][0]
    assert (event["reason"], event["event_type"], event["count"]) == ("BackOff", "Warning", 57)
    assert event["object_name"] == "demo-api-1"
    assert reader.calls[0]["since_seconds"] == 7200


def test_defaults_are_60_minutes_and_100_events() -> None:
    reader = FakeLoki()
    make_client(reader).get(URL, params={"namespace": "demo"})
    assert (reader.calls[0]["since_seconds"], reader.calls[0]["limit"]) == (3600, 100)
    assert reader.calls[0]["logql"] == SELECTOR


def test_namespace_is_required() -> None:
    assert make_client(FakeLoki()).get(URL).status_code == 422


def test_invalid_input_never_reaches_loki() -> None:
    reader = FakeLoki()
    client = make_client(reader)
    bad_params = [
        {"namespace": 'demo"}'},
        {"namespace": "demo", "application": "a b"},
        {"namespace": "demo", "pod": "x{"},
        {"namespace": "demo", "limit": 0},
        {"namespace": "demo", "limit": 501},
        {"namespace": "demo", "since_minutes": 2881},
        {"namespace": "demo", "contains": ""},
        {"namespace": "demo", "contains": "a\nb"},
    ]
    for params in bad_params:
        assert client.get(URL, params=params).status_code == 422, params
    assert reader.calls == []


def test_loki_down_is_503_and_rejection_is_502() -> None:
    down = make_client(FakeLoki(error=LokiUnavailableError("down")))
    assert down.get(URL, params={"namespace": "demo"}).status_code == 503
    rejected = make_client(FakeLoki(error=LokiQueryError("bad")))
    assert rejected.get(URL, params={"namespace": "demo"}).status_code == 502