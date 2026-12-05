"""API tests for the incident history endpoints (real SQLite file in a temporary folder)."""

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import IncidentStoreError
from app.incidents.store import SqlIncidentStore
from app.main import create_app
from tests.fakes import RecordingFakeModel

BASE = "/api/v1/incidents"
MISSING = "00000000-0000-0000-0000-000000000000"


def body(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "title": "demo-api keeps restarting",
        "application_id": "demo-api",
        "environment": "development",
        "namespace": "demo",
        "severity": "high",
        "summary": "Pods restart every minute.",
        "signature_ids": ["oom_killed"],
        "findings": ["logs: Out of memory in 9 lines"],
    }
    fields.update(overrides)
    return fields


class BrokenStore:
    def _fail(self, *args: object, **kwargs: object) -> None:
        raise IncidentStoreError("boom")

    create = get = list_incidents = update = find_similar = _fail

    def close(self) -> None:
        return None


def make_client(store: Any) -> TestClient:
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=Settings(_env_file=None), graph=graph, incident_store=store))


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlIncidentStore]:
    opened = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
    yield opened
    opened.close()


@pytest.fixture
def client(store: SqlIncidentStore) -> TestClient:
    return make_client(store)


def test_create_then_read_back(client: TestClient) -> None:
    response = client.post(BASE, json=body())
    assert response.status_code == 201
    created = response.json()
    assert created["status"] == "open" and created["resolved_at"] is None
    assert (created["application_id"], created["signature_ids"]) == ("demo-api", ["oom_killed"])
    assert client.get(f"{BASE}/{created['id']}").json() == created


def test_invalid_create_is_422(client: TestClient) -> None:
    bad = [
        {},
        body(title="ab"),
        body(title="x" * 201),
        body(application_id="Bad App"),
        body(environment="prod"),
        body(severity="urgent"),
        body(namespace='demo"}'),
        body(signature_ids=["Bad-Id"]),
        body(signature_ids=[f"rule_{n}" for n in range(11)]),
        body(findings=["f"] * 21),
        body(summary="x" * 4001),
        body(status="resolved"),
    ]
    for payload in bad:
        assert client.post(BASE, json=payload).status_code == 422, payload
    assert client.get(BASE).json()["total"] == 0


def test_list_filters_and_paging(client: TestClient) -> None:
    first = client.post(BASE, json=body(title="first incident")).json()
    client.post(BASE, json=body(title="second incident", application_id="other-app", severity="low"))
    client.post(BASE, json=body(title="third incident"))
    client.patch(f"{BASE}/{first['id']}", json={"status": "investigating"})

    everything = client.get(BASE).json()
    assert (everything["total"], everything["count"]) == (3, 3)
    assert [i["title"] for i in everything["items"]] == ["third incident", "second incident", "first incident"]
    assert client.get(BASE, params={"application_id": "other-app"}).json()["total"] == 1
    assert client.get(BASE, params={"severity": "low"}).json()["total"] == 1
    assert client.get(BASE, params={"status": "investigating"}).json()["items"][0]["id"] == first["id"]
    page = client.get(BASE, params={"limit": 1, "offset": 1}).json()
    assert (page["total"], page["count"], page["items"][0]["title"]) == (3, 1, "second incident")


def test_invalid_list_parameters_are_422(client: TestClient) -> None:
    for params in [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"status": "closed"}, {"severity": "urgent"}, {"application_id": "Bad App"}]:
        assert client.get(BASE, params=params).status_code == 422, params


def test_get_unknown_and_invalid_ids(client: TestClient) -> None:
    assert client.get(f"{BASE}/{MISSING}").status_code == 404
    assert client.get(f"{BASE}/not-a-uuid").status_code == 422


def test_update_flow(client: TestClient) -> None:
    created = client.post(BASE, json=body()).json()
    url = f"{BASE}/{created['id']}"

    working = client.patch(url, json={"status": "investigating", "root_cause": "Memory limit too low"})
    assert working.status_code == 200 and working.json()["status"] == "investigating"

    refused = client.patch(url, json={"status": "resolved"})
    assert refused.status_code == 422 and "needs a resolution" in refused.json()["detail"]

    done = client.patch(url, json={"status": "resolved", "resolution": "Raised the memory limit."}).json()
    assert done["status"] == "resolved" and done["resolved_at"] is not None
    assert done["root_cause"] == "Memory limit too low"


def test_invalid_updates(client: TestClient) -> None:
    created = client.post(BASE, json=body()).json()
    url = f"{BASE}/{created['id']}"
    for payload in [{}, {"status": "closed"}, {"severity": "urgent"}, {"root_cause": ""}, {"title": "new title"}, {"root_cause": "x" * 2001}]:
        assert client.patch(url, json=payload).status_code == 422, payload
    assert client.patch(f"{BASE}/{MISSING}", json={"severity": "low"}).status_code == 404


def test_similar_by_problem_ids(client: TestClient) -> None:
    oom = client.post(BASE, json=body(title="oom one")).json()
    client.post(BASE, json=body(title="timeout one", signature_ids=["timeout"]))
    response = client.get(f"{BASE}/similar", params=[("signature_id", "oom_killed"), ("application_id", "demo-api"), ("environment", "development")])
    assert response.status_code == 200
    found = response.json()
    assert [item["incident"]["id"] for item in found] == [oom["id"]]
    assert found[0]["score"] == pytest.approx(1.0)
    assert found[0]["reasons"][0] == "same problems: oom_killed"


def test_similar_needs_valid_problem_ids(client: TestClient) -> None:
    bad = [
        [],
        [("signature_id", "Bad-Id")],
        [("signature_id", f"rule_{n}") for n in range(11)],
        [("signature_id", "oom_killed"), ("limit", "0")],
        [("signature_id", "oom_killed"), ("limit", "11")],
        [("signature_id", "oom_killed"), ("environment", "prod")],
    ]
    for params in bad:
        assert client.get(f"{BASE}/similar", params=params).status_code == 422, params


def test_similar_to_an_incident_excludes_itself(client: TestClient) -> None:
    first = client.post(BASE, json=body(title="oom one")).json()
    second = client.post(BASE, json=body(title="oom two")).json()
    none = client.post(BASE, json=body(title="no problems", signature_ids=[])).json()
    found = client.get(f"{BASE}/{second['id']}/similar").json()
    assert [item["incident"]["id"] for item in found] == [first["id"]]
    assert client.get(f"{BASE}/{none['id']}/similar").json() == []
    assert client.get(f"{BASE}/{MISSING}/similar").status_code == 404
    assert client.get(f"{BASE}/{first['id']}/similar", params={"limit": 0}).status_code == 422


def test_a_broken_database_is_503_and_hides_details() -> None:
    client = make_client(BrokenStore())
    for response in [
        client.post(BASE, json=body()),
        client.get(BASE),
        client.get(f"{BASE}/{MISSING}"),
        client.patch(f"{BASE}/{MISSING}", json={"severity": "low"}),
        client.get(f"{BASE}/similar", params={"signature_id": "oom_killed"}),
        client.get(f"{BASE}/{MISSING}/similar"),
    ]:
        assert response.status_code == 503
        assert "boom" not in response.text


def test_free_text_is_not_written_to_the_audit_log(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="opspilot.audit"):
        created = client.post(BASE, json=body(title="unique-private-title-xyz", summary="unique-private-summary-xyz")).json()
        client.patch(f"{BASE}/{created['id']}", json={"root_cause": "unique-private-cause-xyz"})
    assert "incident_created" in caplog.text and "incident_updated" in caplog.text
    for secret in ["unique-private-title-xyz", "unique-private-summary-xyz", "unique-private-cause-xyz"]:
        assert secret not in caplog.text