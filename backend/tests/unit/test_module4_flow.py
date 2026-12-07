"""The whole of Module 4 in one story (Step 44): events -> incidents -> alerts -> root cause -> approval -> controlled
restart -> verification -> report. Two applications at the same time. Fake cluster, Prometheus, Loki and Redis; real
SQLite files, event pool, incident engine, background runner, alerts, approvals, executor, verifier and API."""

import time
import uuid
from pathlib import Path
from typing import Any

import fakeredis
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.alerts.service import AlertService
from app.alerts.store import SqlAlertStore
from app.approvals.store import SqlApprovalStore
from app.audit.handler import install_audit_handler, remove_audit_handler
from app.audit.store import SqlAuditStore
from app.core.config import Settings
from app.events.models import EventSource, OpsEvent
from app.events.pool import EventWorkerPool
from app.events.sink import RedisEventSink
from app.events.worker import EventWorker
from app.incidents.background import BackgroundRunner
from app.incidents.engine import IncidentEngine, make_incident_handler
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
from tests.unit.test_incident_rca import make_analyzer
from tests.unit.verification_fakes import deployment, pod


class ClusterOfTwoApplications:
    """demo-api was fixed by the restart, demo-web crashes again after it."""

    def list_deployments(self, namespace: str | None = None) -> list[Any]:
        return [deployment(name="demo-api"), deployment(ready=1, unavailable=1, name="demo-web")]

    def list_pods(self, namespace: str | None = None, application_id: str | None = None) -> list[Any]:
        return [
            pod("demo-api-5d8f7c9b6d-abcde"),
            pod("demo-api-5d8f7c9b6d-fghij"),
            pod("demo-web-7c6b5f4d3e-aaaaa", status="CrashLoopBackOff", ready=False, reason="CrashLoopBackOff", restarts=3),
            pod("demo-web-7c6b5f4d3e-bbbbb"),
        ]


def problem(application_id: str, event_type: str, **data: Any) -> OpsEvent:
    base = {"namespace": "demo", "pod": f"{application_id}-abc", "container": "app", "restart_count": 5}
    base.update(data)
    return OpsEvent(
        source=EventSource.KUBERNETES,
        event_type=event_type,
        application_id=application_id,
        environment="development",
        severity_hint="error",
        dedup_key=f"flow:{uuid.uuid4()}",
        data=base,
    )


def test_oom_and_crash_loop_from_event_to_incident_report(tmp_path: Path) -> None:
    shared = f"sqlite:///{(tmp_path / 'ops.db').as_posix()}"
    registry = SqlRegistryStore(shared)
    registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
    for name in ("demo-api", "demo-web"):
        registry.create_application(
            ApplicationCreate(id=name, name=name, environment="staging", cluster_id="kind-local", namespace="demo")
        )
    incidents = SqlIncidentStore(shared)
    alerts = SqlAlertStore(shared)
    approvals = SqlApprovalStore(shared)
    executions = SqlExecutionStore(shared)
    verifications = SqlVerificationStore(shared)
    audit = SqlAuditStore(shared)
    audit_copy = install_audit_handler(audit)  # like the API and the worker do (AUDIT_DB_ENABLED)
    writer = FakeWriter()
    executor = RemediationExecutor(
        approvals, registry, ClusterWriters({"kind-local": "writer.yaml"}, lambda path: writer), executions, enabled=True
    )
    reader = ClusterOfTwoApplications()
    runner = BackgroundRunner(workers=2, max_pending=20)
    engine = IncidentEngine(
        incidents,
        registry,
        window_seconds=900,
        analyzer=make_analyzer(registry, incidents),
        alerts=AlertService(alerts, [], "low"),
        runner=runner,
    )
    client = fakeredis.FakeRedis(decode_responses=True)
    pool = EventWorkerPool(EventWorker(client, handler=make_incident_handler(engine)), concurrency=4, block_seconds=0)
    api = TestClient(
        create_app(
            settings=Settings(_env_file=None),
            graph=build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver()),
            incident_store=incidents,
            registry_store=registry,
            cluster_readers=ClusterReaders(registry, reader, {}, lambda path: reader),  # type: ignore[arg-type]
            alert_store=alerts,
            approval_store=approvals,
            audit_store=audit,
            execution_store=executions,
            verification_store=verifications,
            executor=executor,
        )
    )
    try:
        # 1. Both applications have problems at the same time: an OOMKilled and a CrashLoopBackOff.
        sink = RedisEventSink(client)
        assert sink.publish(problem("demo-api", "k8s.container_oom_killed", exit_code=137))
        assert sink.publish(problem("demo-web", "k8s.crash_loop_back_off", reason="CrashLoopBackOff"))
        assert sink.publish(problem("demo-api", "k8s.crash_loop_back_off", reason="CrashLoopBackOff"))
        pool.start()
        assert pool.wait_until_drained(30) is True
        assert runner.wait_idle(30) is True
        pool.stop(10)

        # 2. One incident per application; the cause (OOMKilled) is in the title of demo-api.
        listed = api.get("/api/v1/incidents").json()
        assert listed["total"] == 2
        by_app = {item["application_id"]: item for item in listed["items"]}
        assert set(by_app) == {"demo-api", "demo-web"}
        api_incident, web_incident = by_app["demo-api"], by_app["demo-web"]
        assert api.get(f"/api/v1/incidents/{api_incident['id']}/events").json().__len__() == 2

        # 3. Alerts were raised, one per incident, and the root cause analysis was kept with its plan.
        raised = api.get("/api/v1/alerts").json()["items"]
        assert sorted(a["incident_id"] for a in raised if a["kind"] == "incident_opened") == sorted([api_incident["id"], web_incident["id"]])
        analysis = api.get(f"/api/v1/incidents/{api_incident['id']}/analyses").json()[0]
        assert analysis["status"] == "problem_found" and analysis["root_cause_id"] == "oom_killed"
        assert any(step["requires_approval"] for step in analysis["diagnosis"]["remediation"])
        assert api.get(f"/api/v1/incidents/{api_incident['id']}").json()["root_cause"]

        # 4. Nothing was changed in the cluster by detection or analysis.
        assert writer.calls == []

        # 5. A person asks, another approves; a dry run first, then the real restart, for both applications.
        executed: dict[str, str] = {}
        for incident, deployment_name in ((api_incident, "demo-api"), (web_incident, "demo-web")):
            request = api.post(
                f"/api/v1/incidents/{incident['id']}/approvals",
                json={"deployment": deployment_name, "reason": "Restart after the investigation", "requested_by": "carol"},
            )
            assert request.status_code == 201
            approval_id = request.json()["id"]
            assert api.post(f"/api/v1/approvals/{approval_id}/approve", json={"decided_by": "alice"}).status_code == 200
            body = {"executed_by": "alice", "confirm_deployment": deployment_name}
            dry = api.post(f"/api/v1/approvals/{approval_id}/dry-run", json=body)
            assert dry.status_code == 200 and dry.json()["mode"] == "dry_run"
            real = api.post(f"/api/v1/approvals/{approval_id}/execute", json=body)
            assert real.status_code == 200 and real.json()["status"] == "succeeded"
            executed[deployment_name] = real.json()["id"]
        assert writer.applied == 2

        # 6. Verification: demo-api is fixed and its incident is resolved; demo-web crashes again and stays open.
        fixed = api.post(f"/api/v1/executions/{executed['demo-api']}/verify", json={"verified_by": "alice"}).json()
        broken = api.post(f"/api/v1/executions/{executed['demo-web']}/verify", json={"verified_by": "alice"}).json()
        assert (fixed["verdict"], fixed["incident_resolved"]) == ("resolved", True)
        assert broken["verdict"] == "not_resolved" and broken["incident_resolved"] is False
        assert api.get(f"/api/v1/incidents/{api_incident['id']}").json()["status"] == "resolved"
        assert api.get(f"/api/v1/incidents/{web_incident['id']}").json()["status"] != "resolved"

        # 7. The report of each incident tells its own story, from stored facts only.
        good = api.get(f"/api/v1/incidents/{api_incident['id']}/report").json()
        bad = api.get(f"/api/v1/incidents/{web_incident['id']}/report").json()
        assert good["outcome"].startswith("Resolved.") and not bad["outcome"].startswith("Resolved.")
        assert [v["verdict"] for v in good["verifications"]] == ["resolved"]
        assert [v["verdict"] for v in bad["verifications"]] == ["not_resolved"]
        text = api.get(f"/api/v1/incidents/{api_incident['id']}/report", params={"format": "markdown"}).text
        assert "## Timeline" in text and "demo-api" in text

        # 8. The audit log has the trail of the decisions and the changes.
        for event in ("approval_requested", "approval_approved", "execution_succeeded", "incident_opened"):
            assert api.get("/api/v1/audit", params={"event": event}).json()["total"] >= 1, event
    finally:
        pool.stop(5)
        runner.shutdown(5)
        remove_audit_handler(audit_copy)
        for store in (registry, incidents, alerts, approvals, executions, verifications, audit):
            store.close()
