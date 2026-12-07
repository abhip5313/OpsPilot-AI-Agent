"""Tests for the verification and report endpoints: the whole story from approval to report (fake cluster)."""

from collections.abc import Callable
from dataclasses import dataclass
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
from app.integrations.cluster_readers import ClusterReaders
from app.main import create_app
from app.registry.models import ApplicationCreate, ClusterCreate
from app.registry.store import SqlRegistryStore
from app.remediation.cluster_writers import ClusterWriters
from app.remediation.executor import RemediationExecutor
from app.remediation.store import SqlExecutionStore
from app.verification.store import SqlVerificationStore
from tests.fakes import RecordingFakeModel
from tests.unit.remediation_fakes import FakeWriter
from tests.unit.verification_fakes import HEALTHY, FakeReader, deployment, pod

MISSING = "00000000-0000-0000-0000-000000000000"
BODY: dict[str, Any] = {"executed_by": "alice", "confirm_deployment": "demo-api"}
VERIFY: dict[str, Any] = {"verified_by": "alice"}


@dataclass
class Env:
    client: TestClient
    incident_id: str
    reader: FakeReader


@pytest.fixture
def make_env(tmp_path: Path, request: pytest.FixtureRequest) -> Callable[..., Env]:
    def build(snapshots: list | None = None) -> Env:
        shared = f"sqlite:///{(tmp_path / 'ops.db').as_posix()}"
        registry = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
        registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
        registry.create_application(
            ApplicationCreate(id="demo-api", name="Demo API", environment="staging", cluster_id="kind-local", namespace="demo")
        )
        incidents = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
        incident_id = incidents.create(
            IncidentCreate(title="Container crash loop", application_id="demo-api", environment="staging", namespace="demo")
        ).id
        approvals = SqlApprovalStore(shared)
        executions = SqlExecutionStore(shared)
        verifications = SqlVerificationStore(shared)
        audit = SqlAuditStore(shared)
        reader = FakeReader(snapshots or [HEALTHY])
        executor = RemediationExecutor(
            approvals, registry, ClusterWriters({"kind-local": "writer.yaml"}, lambda path: FakeWriter()), executions, enabled=True
        )
        app = create_app(
            settings=Settings(_env_file=None),
            graph=build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver()),
            incident_store=incidents,
            registry_store=registry,
            cluster_readers=ClusterReaders(registry, reader, {}, lambda path: reader),  # type: ignore[arg-type]
            approval_store=approvals,
            audit_store=audit,
            execution_store=executions,
            verification_store=verifications,
            executor=executor,
        )
        for store in (registry, incidents, approvals, executions, verifications, audit):
            request.addfinalizer(store.close)
        return Env(TestClient(app), incident_id, reader)

    return build


def executed_id(env: Env) -> str:
    created = env.client.post(
        f"/api/v1/incidents/{env.incident_id}/approvals",
        json={"deployment": "demo-api", "reason": "Restart after the fix", "requested_by": "carol"},
    )
    assert created.status_code == 201
    approval_id = created.json()["id"]
    assert env.client.post(f"/api/v1/approvals/{approval_id}/approve", json={"decided_by": "alice"}).status_code == 200
    done = env.client.post(f"/api/v1/approvals/{approval_id}/execute", json=BODY)
    assert done.status_code == 200
    return str(done.json()["id"])


def test_the_whole_story_execute_verify_resolve_and_report(make_env: Callable[..., Env]) -> None:
    env = make_env()
    execution_id = executed_id(env)

    checked = env.client.post(f"/api/v1/executions/{execution_id}/verify", json=VERIFY)
    assert checked.status_code == 200
    body = checked.json()
    assert (body["verdict"], body["incident_resolved"], body["verified_by"], body["attempts"]) == ("resolved", True, "alice", 1)
    assert body["observation"]["ready_replicas"] == 2

    incident = env.client.get(f"/api/v1/incidents/{env.incident_id}").json()
    assert incident["status"] == "resolved" and "Verified automatically" in incident["resolution"]

    listed = env.client.get("/api/v1/verifications", params={"incident_id": env.incident_id}).json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == body["id"]
    assert env.client.get(f"/api/v1/verifications/{body['id']}").json()["verdict"] == "resolved"
    assert env.client.get("/api/v1/verifications", params={"verdict": "not_resolved"}).json()["total"] == 0
    audit = env.client.get("/api/v1/audit", params={"event": "verification_resolved"}).json()
    assert audit["total"] == 1 and audit["items"][0]["actor"] == "alice"

    report = env.client.get(f"/api/v1/incidents/{env.incident_id}/report")
    assert report.status_code == 200
    data = report.json()
    assert data["outcome"].startswith("Resolved.")
    assert [item["status"] for item in data["executions"]] == ["succeeded"]
    assert [item["verdict"] for item in data["verifications"]] == ["resolved"]
    assert data["approvals"][0]["status"] == "used" and data["audit_records"] >= 4
    kinds = [entry["kind"] for entry in data["timeline"]]
    assert kinds[0] == "incident" and "approval" in kinds and "execution" in kinds and "verification" in kinds
    times = [entry["at"] for entry in data["timeline"]]
    assert times == sorted(times)

    text = env.client.get(f"/api/v1/incidents/{env.incident_id}/report", params={"format": "markdown"})
    assert text.status_code == 200 and text.headers["content-type"].startswith("text/markdown")
    assert "# Incident report: Container crash loop" in text.text and "## Timeline" in text.text
    assert "Resolved." in text.text


def test_a_restart_that_did_not_fix_the_problem_is_reported_as_not_resolved(make_env: Callable[..., Env]) -> None:
    crashing = (
        deployment(ready=1, unavailable=1),
        [pod(status="CrashLoopBackOff", ready=False, reason="CrashLoopBackOff", restarts=3), pod("demo-api-5d8f7c9b6d-fghij")],
    )
    env = make_env([crashing])
    execution_id = executed_id(env)
    body = env.client.post(f"/api/v1/executions/{execution_id}/verify", json=VERIFY).json()
    assert body["verdict"] == "not_resolved" and body["incident_resolved"] is False
    assert env.client.get(f"/api/v1/incidents/{env.incident_id}").json()["status"] == "open"
    report = env.client.get(f"/api/v1/incidents/{env.incident_id}/report").json()
    assert report["outcome"].startswith("Not resolved.")


def test_a_dry_run_cannot_be_verified(make_env: Callable[..., Env]) -> None:
    env = make_env()
    created = env.client.post(
        f"/api/v1/incidents/{env.incident_id}/approvals",
        json={"deployment": "demo-api", "reason": "Restart after the fix", "requested_by": "carol"},
    ).json()
    env.client.post(f"/api/v1/approvals/{created['id']}/approve", json={"decided_by": "alice"})
    dry = env.client.post(f"/api/v1/approvals/{created['id']}/dry-run", json=BODY).json()
    response = env.client.post(f"/api/v1/executions/{dry['id']}/verify", json=VERIFY)
    assert response.status_code == 409 and "execution_not_verifiable" in response.json()["detail"]
    assert env.reader.looks == 0


def test_bad_requests_are_refused(make_env: Callable[..., Env]) -> None:
    env = make_env()
    assert env.client.post(f"/api/v1/executions/{MISSING}/verify", json=VERIFY).status_code == 404
    assert env.client.post("/api/v1/executions/not-an-id/verify", json=VERIFY).status_code == 422
    execution_id = executed_id(env)
    for body in ({}, {"verified_by": "alice", "wait_seconds": 601}, {"verified_by": "alice", "extra": 1}, {"verified_by": "x"}):
        assert env.client.post(f"/api/v1/executions/{execution_id}/verify", json=body).status_code == 422
    assert env.client.get(f"/api/v1/verifications/{MISSING}").status_code == 404
    assert env.client.get("/api/v1/verifications", params={"verdict": "maybe"}).status_code == 422
    assert env.client.get("/api/v1/verifications", params={"limit": 0}).status_code == 422


def test_the_report_of_an_unknown_incident_or_a_bad_format_is_refused(make_env: Callable[..., Env]) -> None:
    env = make_env()
    assert env.client.get(f"/api/v1/incidents/{MISSING}/report").status_code == 404
    assert env.client.get("/api/v1/incidents/not-an-id/report").status_code == 422
    assert env.client.get(f"/api/v1/incidents/{env.incident_id}/report", params={"format": "pdf"}).status_code == 422


def test_the_report_of_an_incident_without_any_change(make_env: Callable[..., Env]) -> None:
    env = make_env()
    data = env.client.get(f"/api/v1/incidents/{env.incident_id}/report").json()
    assert data["outcome"] == "No change was made by OpsPilot."
    assert data["approvals"] == [] and data["executions"] == [] and data["verifications"] == []
    assert [entry["kind"] for entry in data["timeline"]] == ["incident"]