"""API tests for the read-only log endpoints (fake Loki)."""

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import LokiQueryError, LokiUnavailableError
from app.main import create_app
from tests.fakes import RecordingFakeModel
from tests.loki_fakes import FakeLoki, entry

BASE = "/api/v1/logs"


def make_client(reader: FakeLoki) -> TestClient:
    settings = Settings(_env_file=None)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=settings, graph=graph, loki_reader=reader))


def test_search_returns_entries_and_builds_the_query() -> None:
    reader = FakeLoki(entries=[entry("stress: info: dispatching hogs")])
    response = make_client(reader).get(
        f"{BASE}/search", params={"namespace": "demo", "application": "demo-api", "since_minutes": 60, "limit": 20}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["entries"][0]["line"] == "stress: info: dispatching hogs"
    assert body["query"] == '{namespace="demo",application="demo-api"}'
    assert reader.calls == [{"logql": body["query"], "limit": 20, "since_seconds": 3600}]


def test_text_filter_reaches_loki_escaped() -> None:
    reader = FakeLoki()
    make_client(reader).get(f"{BASE}/search", params={"namespace": "demo", "contains": 'a"b'})
    assert reader.calls[0]["logql"] == r'{namespace="demo"} |= "a\"b"'


def test_defaults_are_15_minutes_and_100_lines() -> None:
    reader = FakeLoki()
    make_client(reader).get(f"{BASE}/search", params={"namespace": "demo"})
    assert (reader.calls[0]["since_seconds"], reader.calls[0]["limit"]) == (900, 100)


def test_namespace_is_required() -> None:
    assert make_client(FakeLoki()).get(f"{BASE}/search").status_code == 422


def test_invalid_input_never_reaches_loki() -> None:
    reader = FakeLoki()
    client = make_client(reader)
    bad_params = [
        {"namespace": 'demo"}'},
        {"namespace": "demo", "application": "a b"},
        {"namespace": "demo", "pod": "x{"},
        {"namespace": "demo", "limit": 0},
        {"namespace": "demo", "limit": 501},
        {"namespace": "demo", "since_minutes": 0},
        {"namespace": "demo", "since_minutes": 2881},
        {"namespace": "demo", "contains": ""},
        {"namespace": "demo", "contains": "x" * 101},
    ]
    for params in bad_params:
        assert client.get(f"{BASE}/search", params=params).status_code == 422, params
    assert reader.calls == []


def test_control_characters_in_the_text_filter_are_422() -> None:
    reader = FakeLoki()
    response = make_client(reader).get(f"{BASE}/search", params={"namespace": "demo", "contains": "a\nb"})
    assert response.status_code == 422
    assert reader.calls == []


def test_applications_endpoint() -> None:
    reader = FakeLoki(applications=["demo-api", "demo-web"])
    response = make_client(reader).get(f"{BASE}/applications")
    assert response.status_code == 200
    assert response.json() == ["demo-api", "demo-web"]
    assert reader.calls == [{"label": "application"}]


def test_loki_down_is_503() -> None:
    client = make_client(FakeLoki(error=LokiUnavailableError("down")))
    assert client.get(f"{BASE}/search", params={"namespace": "demo"}).status_code == 503
    assert client.get(f"{BASE}/applications").status_code == 503


def test_loki_rejecting_the_request_is_502() -> None:
    client = make_client(FakeLoki(error=LokiQueryError("bad")))
    assert client.get(f"{BASE}/search", params={"namespace": "demo"}).status_code == 502