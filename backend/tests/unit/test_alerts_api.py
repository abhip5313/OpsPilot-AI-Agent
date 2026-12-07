"""Tests for the alert endpoints (real SQLite files)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.alerts.models import NewAlert
from app.alerts.store import SqlAlertStore
from app.core.config import Settings
from app.incidents.store import SqlIncidentStore
from app.main import create_app
from app.registry.store import SqlRegistryStore
from tests.fakes import RecordingFakeModel

INCIDENT_A = "11111111-1111-4111-8111-111111111111"
INCIDENT_B = "22222222-2222-4222-8222-222222222222"
MISSING = "00000000-0000-0000-0000-000000000000"
BASE = "/api/v1/alerts"


@pytest.fixture
def alerts(tmp_path: Path) -> Iterator[SqlAlertStore]:
    opened = SqlAlertStore(f"sqlite:///{(tmp_path / 'alerts.db').as_posix()}")
    yield opened
    opened.close()


@pytest.fixture
def client(tmp_path: Path, alerts: SqlAlertStore) -> Iterator[TestClient]:
    registry = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
    incidents = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    app = create_app(
        settings=Settings(_env_file=None),
        graph=graph,
        incident_store=incidents,
        registry_store=registry,
        alert_store=alerts,
    )
    yield TestClient(app)
    registry.close()
    incidents.close()


def keep(alerts: SqlAlertStore, **overrides: Any) -> str:
    fields: dict[str, Any] = {
        "incident_id": INCIDENT_A,
        "application_id": "shop-api",
        "environment": "production",
        "severity": "critical",
        "kind": "incident_opened",
        "title": "Container crash loop in shop-api",
        "message": "A new critical incident was opened",
    }
    fields.update(overrides)
    saved = alerts.save(NewAlert(**fields))
    assert saved is not None
    return saved.id


def test_alerts_are_listed_and_filtered(client: TestClient, alerts: SqlAlertStore) -> None:
    first = keep(alerts, severity="high")
    second = keep(alerts, incident_id=INCIDENT_B)
    body = client.get(BASE).json()
    assert (body["total"], body["count"], [item["id"] for item in body["items"]]) == (2, 2, [second, first])
    assert client.get(BASE, params={"severity": "high"}).json()["total"] == 1
    assert client.get(BASE, params={"incident_id": INCIDENT_B}).json()["total"] == 1
    assert client.get(BASE, params={"status": "acknowledged"}).json()["total"] == 0
    assert client.get(BASE, params={"limit": 1, "offset": 1}).json()["items"][0]["id"] == first


def test_one_alert_is_read_and_acknowledged(client: TestClient, alerts: SqlAlertStore) -> None:
    alert_id = keep(alerts)
    assert client.get(f"{BASE}/{alert_id}").json()["status"] == "new"
    acknowledged = client.post(f"{BASE}/{alert_id}/acknowledge")
    assert acknowledged.status_code == 200
    body = acknowledged.json()
    assert body["status"] == "acknowledged" and body["acknowledged_at"] is not None
    again = client.post(f"{BASE}/{alert_id}/acknowledge").json()
    assert again["acknowledged_at"] == body["acknowledged_at"]
    assert client.get(BASE, params={"status": "new"}).json()["total"] == 0


def test_the_errors(client: TestClient) -> None:
    assert client.get(f"{BASE}/{MISSING}").status_code == 404
    assert client.post(f"{BASE}/{MISSING}/acknowledge").status_code == 404
    assert client.get(f"{BASE}/not-an-id").status_code == 422
    assert client.post(f"{BASE}/not-an-id/acknowledge").status_code == 422
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"status": "gone"}, {"severity": "urgent"}, {"incident_id": "x"}):
        assert client.get(BASE, params=params).status_code == 422