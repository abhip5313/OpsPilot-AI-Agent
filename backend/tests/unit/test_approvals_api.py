"""Tests for the approval and audit endpoints (real SQLite files)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.approvals.store import SqlApprovalStore
from app.audit.store import SqlAuditStore
from app.core.config import Settings
from app.incidents.models import IncidentCreate
from app.incidents.store import SqlIncidentStore
from app.main import create_app
from app.registry.models import ApplicationCreate, ClusterCreate
from app.registry.store import SqlRegistryStore
from tests.fakes import RecordingFakeModel

MISSING = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def incidents(tmp_path: Path) -> Iterator[SqlIncidentStore]:
    opened = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
    yield opened
    opened.close()


@pytest.fixture
def client(tmp_path: Path, incidents: SqlIncidentStore) -> Iterator[TestClient]:
    registry = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
    registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
    registry.create_application(
        ApplicationCreate(id="shop-api", name="Shop API", environment="production", cluster_id="kind-local", namespace="shop")
    )
    shared = f"sqlite:///{(tmp_path / 'approvals.db').as_posix()}"
    approvals = SqlApprovalStore(shared)
    audit = SqlAuditStore(shared)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    app = create_app(
        settings=Settings(_env_file=None),
        graph=graph,
        incident_store=incidents,
        registry_store=registry,
        approval_store=approvals,
        audit_store=audit,
    )
    yield TestClient(app)
    registry.close()
    approvals.close()
    audit.close()


def new_incident(incidents: SqlIncidentStore) -> str:
    return incidents.create(
        IncidentCreate(title="Container crash loop", application_id="shop-api", environment="production", namespace="shop")
    ).id


def request_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"deployment": "shop-api", "reason": "Restart after the fix", "requested_by": "carol"}
    body.update(overrides)
    return body


def test_the_whole_flow_is_visible_in_the_audit_log(client: TestClient, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents)
    created = client.post(f"/api/v1/incidents/{incident_id}/approvals", json=request_body())
    assert created.status_code == 201
    approval = created.json()
    assert (approval["status"], approval["namespace"], approval["cluster_id"]) == ("pending", "shop", "kind-local")

    assert client.get("/api/v1/approvals", params={"status": "pending"}).json()["total"] == 1
    assert client.get(f"/api/v1/approvals/{approval['id']}").json()["id"] == approval["id"]

    approved = client.post(f"/api/v1/approvals/{approval['id']}/approve", json={"decided_by": "alice", "comment": "OK"})
    assert approved.status_code == 200
    body = approved.json()
    assert (body["status"], body["decided_by"], body["decision_comment"]) == ("approved", "alice", "OK")
    assert body["valid_until"] is not None

    assert client.get("/api/v1/approvals", params={"status": "pending"}).json()["total"] == 0
    assert client.get("/api/v1/approvals", params={"status": "approved", "incident_id": incident_id}).json()["total"] == 1

    events = [item["event"] for item in client.get("/api/v1/audit", params={"incident_id": incident_id}).json()["items"]]
    assert events == ["approval_approved", "approval_requested"]
    only = client.get("/api/v1/audit", params={"event": "approval_approved"}).json()
    assert only["total"] == 1 and only["items"][0]["actor"] == "alice"


def test_a_request_can_be_rejected_only_with_a_reason(client: TestClient, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents)
    approval = client.post(f"/api/v1/incidents/{incident_id}/approvals", json=request_body()).json()
    url = f"/api/v1/approvals/{approval['id']}/reject"
    assert client.post(url, json={"decided_by": "bob"}).status_code == 422
    assert client.post(url, json={"decided_by": "bob", "comment": "no"}).status_code == 422
    rejected = client.post(url, json={"decided_by": "bob", "comment": "Wrong Deployment"})
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"


def test_a_decision_is_made_once(client: TestClient, incidents: SqlIncidentStore) -> None:
    approval = client.post(f"/api/v1/incidents/{new_incident(incidents)}/approvals", json=request_body()).json()
    base = f"/api/v1/approvals/{approval['id']}"
    assert client.post(f"{base}/approve", json={"decided_by": "alice"}).status_code == 200
    again = client.post(f"{base}/reject", json={"decided_by": "bob", "comment": "Too late"})
    assert again.status_code == 409 and "approved" in again.json()["detail"]
    assert client.get(base).json()["status"] == "approved"
    refused = client.get("/api/v1/audit", params={"event": "approval_decision_refused"}).json()
    assert refused["total"] == 1 and refused["items"][0]["actor"] == "bob"


def test_the_same_request_twice_is_a_conflict(client: TestClient, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents)
    first = client.post(f"/api/v1/incidents/{incident_id}/approvals", json=request_body())
    second = client.post(f"/api/v1/incidents/{incident_id}/approvals", json=request_body())
    assert first.status_code == 201 and second.status_code == 409
    assert first.json()["id"] in second.json()["detail"]


def test_the_errors(client: TestClient, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents)
    assert client.post(f"/api/v1/incidents/{MISSING}/approvals", json=request_body()).status_code == 404
    assert client.get(f"/api/v1/approvals/{MISSING}").status_code == 404
    assert client.post(f"/api/v1/approvals/{MISSING}/approve", json={"decided_by": "alice"}).status_code == 404
    assert client.post(f"/api/v1/approvals/{MISSING}/reject", json={"decided_by": "alice", "comment": "Nope"}).status_code == 404
    assert client.get("/api/v1/approvals/not-an-id").status_code == 422
    assert client.post("/api/v1/incidents/not-an-id/approvals", json=request_body()).status_code == 422
    for bad in (
        request_body(deployment="Bad_Name"),
        request_body(action_type="delete_namespace"),
        request_body(namespace="kube-system"),
        request_body(reason="x"),
        request_body(requested_by="<script>"),
    ):
        assert client.post(f"/api/v1/incidents/{incident_id}/approvals", json=bad).status_code == 422
    for params in ({"status": "gone"}, {"limit": 0}, {"limit": 101}, {"offset": -1}, {"incident_id": "x"}):
        assert client.get("/api/v1/approvals", params=params).status_code == 422
    for params in ({"event": "Bad Event"}, {"limit": 0}, {"limit": 201}, {"offset": -1}, {"incident_id": "x"}):
        assert client.get("/api/v1/audit", params=params).status_code == 422