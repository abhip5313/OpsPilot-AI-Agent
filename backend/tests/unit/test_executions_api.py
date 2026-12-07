"""Tests for the execution endpoints (fake cluster, real SQLite files)."""

from collections.abc import Callable, Iterator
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
from app.core.exceptions import KubernetesUnavailableError
from app.incidents.models import IncidentCreate
from app.incidents.store import SqlIncidentStore
from app.main import create_app
from app.registry.models import ApplicationCreate, ClusterCreate
from app.registry.store import SqlRegistryStore
from app.remediation.cluster_writers import ClusterWriters
from app.remediation.executor import RemediationExecutor
from app.remediation.store import SqlExecutionStore
from tests.fakes import RecordingFakeModel
from tests.unit.remediation_fakes import STAMP, FakeWriter

MISSING = "00000000-0000-0000-0000-000000000000"


@dataclass
class Env:
    client: TestClient
    incident_id: str
    writer: FakeWriter


@pytest.fixture
def make_env(tmp_path: Path, request: pytest.FixtureRequest) -> Callable[..., Env]:
    def build(writer: FakeWriter | None = None, enabled: bool = True) -> Env:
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
        audit = SqlAuditStore(shared)
        fake = writer or FakeWriter()
        executor = RemediationExecutor(
            approvals, registry, ClusterWriters({"kind-local": "writer.yaml"}, lambda path: fake), executions, enabled=enabled
        )
        graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
        app = create_app(
            settings=Settings(_env_file=None),
            graph=graph,
            incident_store=incidents,
            registry_store=registry,
            approval_store=approvals,
            audit_store=audit,
            execution_store=executions,
            executor=executor,
        )
        for store in (registry, incidents, approvals, executions, audit):
            request.addfinalizer(store.close)
        return Env(TestClient(app), incident_id, fake)

    return build


def approved_id(env: Env) -> str:
    created = env.client.post(
        f"/api/v1/incidents/{env.incident_id}/approvals",
        json={"deployment": "demo-api", "reason": "Restart after the fix", "requested_by": "carol"},
    )
    assert created.status_code == 201
    approval_id = created.json()["id"]
    assert env.client.post(f"/api/v1/approvals/{approval_id}/approve", json={"decided_by": "alice"}).status_code == 200
    return str(approval_id)


BODY: dict[str, Any] = {"executed_by": "alice", "confirm_deployment": "demo-api"}


def test_the_whole_flow_dry_run_execute_and_history(make_env: Callable[..., Env]) -> None:
    env = make_env()
    approval_id = approved_id(env)

    dry = env.client.post(f"/api/v1/approvals/{approval_id}/dry-run", json=BODY)
    assert dry.status_code == 200 and dry.json()["status"] == "dry_run_ok"
    assert env.client.get(f"/api/v1/approvals/{approval_id}").json()["status"] == "approved"

    done = env.client.post(f"/api/v1/approvals/{approval_id}/execute", json=BODY)
    assert done.status_code == 200
    body = done.json()
    assert (body["status"], body["mode"], body["restarted_at"], body["namespace"]) == ("succeeded", "execute", STAMP, "demo")
    assert env.client.get(f"/api/v1/approvals/{approval_id}").json()["status"] == "used"

    again = env.client.post(f"/api/v1/approvals/{approval_id}/execute", json=BODY)
    assert again.status_code == 409 and "approval_used" in again.json()["detail"]
    assert env.writer.applied == 1

    history = env.client.get("/api/v1/executions", params={"approval_id": approval_id}).json()
    assert [item["status"] for item in history["items"]] == ["refused", "succeeded", "dry_run_ok"]
    assert env.client.get("/api/v1/executions", params={"status": "succeeded"}).json()["total"] == 1
    assert env.client.get("/api/v1/executions", params={"mode": "dry_run"}).json()["total"] == 1
    assert env.client.get(f"/api/v1/executions/{body['id']}").json()["id"] == body["id"]
    audit = env.client.get("/api/v1/audit", params={"event": "execution_succeeded"}).json()
    assert audit["total"] == 1 and audit["items"][0]["actor"] == "alice"


def test_nothing_runs_while_the_executor_is_off(make_env: Callable[..., Env]) -> None:
    env = make_env(enabled=False)
    approval_id = approved_id(env)
    for action in ("dry-run", "execute"):
        response = env.client.post(f"/api/v1/approvals/{approval_id}/{action}", json=BODY)
        assert response.status_code == 409 and "executor_disabled" in response.json()["detail"]
    assert env.writer.calls == []


def test_an_approval_that_was_never_approved_is_refused(make_env: Callable[..., Env]) -> None:
    env = make_env()
    created = env.client.post(
        f"/api/v1/incidents/{env.incident_id}/approvals",
        json={"deployment": "demo-api", "reason": "Restart it please", "requested_by": "carol"},
    ).json()
    response = env.client.post(f"/api/v1/approvals/{created['id']}/execute", json=BODY)
    assert response.status_code == 409 and "approval_pending" in response.json()["detail"]
    assert env.writer.calls == []


def test_a_wrong_confirmation_is_refused(make_env: Callable[..., Env]) -> None:
    env = make_env()
    approval_id = approved_id(env)
    response = env.client.post(
        f"/api/v1/approvals/{approval_id}/execute", json={"executed_by": "alice", "confirm_deployment": "demo-web"}
    )
    assert response.status_code == 409 and "confirmation_mismatch" in response.json()["detail"]
    assert env.client.get(f"/api/v1/approvals/{approval_id}").json()["status"] == "approved"


def test_a_cluster_failure_is_a_bad_gateway(make_env: Callable[..., Env]) -> None:
    env = make_env(FakeWriter(apply_error=KubernetesUnavailableError("Kubernetes API error 500")))
    approval_id = approved_id(env)
    response = env.client.post(f"/api/v1/approvals/{approval_id}/execute", json=BODY)
    assert response.status_code == 502 and "apply_failed" in response.json()["detail"]
    assert env.client.get("/api/v1/executions", params={"status": "failed"}).json()["total"] == 1


def test_the_errors(make_env: Callable[..., Env]) -> None:
    env = make_env()
    assert env.client.post(f"/api/v1/approvals/{MISSING}/execute", json=BODY).status_code == 404
    assert env.client.post(f"/api/v1/approvals/{MISSING}/dry-run", json=BODY).status_code == 404
    assert env.client.post("/api/v1/approvals/not-an-id/execute", json=BODY).status_code == 422
    for bad in (
        {"executed_by": "alice"},
        {"confirm_deployment": "demo-api"},
        {**BODY, "confirm_deployment": "Bad_Name"},
        {**BODY, "executed_by": "<x>"},
        {**BODY, "namespace": "kube-system"},
    ):
        assert env.client.post(f"/api/v1/approvals/{MISSING}/execute", json=bad).status_code == 422
    assert env.client.get(f"/api/v1/executions/{MISSING}").status_code == 404
    assert env.client.get("/api/v1/executions/not-an-id").status_code == 422
    for params in ({"status": "gone"}, {"mode": "other"}, {"limit": 0}, {"limit": 101}, {"offset": -1}, {"approval_id": "x"}):
        assert env.client.get("/api/v1/executions", params=params).status_code == 422