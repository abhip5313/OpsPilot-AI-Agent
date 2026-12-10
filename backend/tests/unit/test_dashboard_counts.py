"""The grouped counts that the overview uses (Module 5, Step 55)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import event

from app.alerts.models import NewAlert
from app.alerts.store import SqlAlertStore
from app.approvals.models import NewApproval
from app.approvals.store import SqlApprovalStore
from app.dashboard.service import DashboardService
from app.incidents.models import IncidentCreate, IncidentStatus, IncidentUpdate
from app.incidents.store import SqlIncidentStore
from app.registry.models import ApplicationCreate, ApplicationUpdate, ClusterCreate
from app.registry.store import SqlRegistryStore

INCIDENT = "11111111-1111-4111-8111-111111111111"
# one grouped query for the incidents, the 5 newest (a count and a page), alerts, approvals, applications, clusters
MAX_STATEMENTS = 8


def url(tmp_path: Path, name: str) -> str:
    return f"sqlite:///{(tmp_path / (name + '.db')).as_posix()}"


def incident(store: SqlIncidentStore, severity: str, application: str = "shop-api") -> str:
    data = IncidentCreate(title="Crash loop", application_id=application, environment="production", namespace="shop", severity=severity)
    return store.create(data).id


def approval(deployment: str) -> NewApproval:
    return NewApproval(
        incident_id=INCIDENT, application_id="shop-api", environment="production", cluster_id="kind-local", namespace="shop",
        action_type="rollout_restart", deployment=deployment, reason="Stuck after a bad config", requested_by="carol",
    )


def test_incidents_are_counted_by_status_and_severity_in_one_grouped_result(tmp_path: Path) -> None:
    store = SqlIncidentStore(url(tmp_path, "i"))
    try:
        assert store.count_by_status_and_severity() == {}
        incident(store, "critical")
        incident(store, "critical", "shop-web")
        investigating = incident(store, "low")
        store.update(investigating, IncidentUpdate(status=IncidentStatus.INVESTIGATING))
        done = incident(store, "high")
        store.update(done, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Restarted"))
        assert store.count_by_status_and_severity() == {
            ("open", "critical"): 2,
            ("investigating", "low"): 1,
            ("resolved", "high"): 1,
        }
    finally:
        store.close()


def test_alerts_are_counted_by_severity_for_one_status(tmp_path: Path) -> None:
    store = SqlAlertStore(url(tmp_path, "a"))
    try:
        assert store.count_by_severity("new") == {}
        ids = []
        for index, severity in enumerate(("high", "high", "critical")):
            saved = store.save(
                NewAlert(
                    incident_id=f"{index + 1}{index + 1}{index + 1}{index + 1}{index + 1}{index + 1}{index + 1}{index + 1}-2222-4222-8222-222222222222",
                    application_id="shop-api", environment="production", severity=severity,
                    kind="incident_opened", title=f"Alert {index}", message=f"Message {index}",
                )
            )
            assert saved is not None
            ids.append(saved.id)
        store.acknowledge(ids[0])
        assert store.count_by_severity("new") == {"high": 1, "critical": 1}
        assert store.count_by_severity("acknowledged") == {"high": 1}
    finally:
        store.close()


def test_a_pending_request_counts_until_it_expires(tmp_path: Path) -> None:
    now = [datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)]
    store = SqlApprovalStore(url(tmp_path, "p"), ttl_seconds=600, valid_seconds=300, clock=lambda: now[0])
    try:
        assert store.count_pending() == 0
        store.create(approval("shop-api"))
        store.create(approval("shop-web"))
        assert store.count_pending() == 2
        assert store.count_pending() == store.list_approvals(status="pending", limit=1).total
        now[0] += timedelta(minutes=11)  # the requests live 10 minutes
        assert store.count_pending() == 0 == store.list_approvals(status="pending", limit=1).total
    finally:
        store.close()


def test_applications_and_clusters_are_counted_and_an_inactive_one_is_not_active(tmp_path: Path) -> None:
    store = SqlRegistryStore(url(tmp_path, "r"))
    try:
        assert store.count_applications() == (0, 0) and store.count_clusters() == 0
        store.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
        for app_id in ("shop-api", "shop-web", "shop-old"):
            store.create_application(
                ApplicationCreate(id=app_id, name=app_id, environment="production", cluster_id="kind-local", namespace="shop")
            )
        store.update_application("shop-old", ApplicationUpdate(active=False))
        assert store.count_applications() == (3, 2)
        assert store.count_clusters() == 1
        assert store.count_applications() == (
            store.list_applications(limit=1).total,
            store.list_applications(active_only=True, limit=1).total,
        )
    finally:
        store.close()


def test_one_overview_needs_only_a_few_statements_however_much_data_there_is(tmp_path: Path) -> None:
    registry = SqlRegistryStore(url(tmp_path, "r"))
    incidents = SqlIncidentStore(url(tmp_path, "i"))
    alerts = SqlAlertStore(url(tmp_path, "a"))
    approvals = SqlApprovalStore(url(tmp_path, "p"))
    stores = (registry, incidents, alerts, approvals)
    try:
        registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
        registry.create_application(
            ApplicationCreate(id="shop-api", name="shop-api", environment="production", cluster_id="kind-local", namespace="shop")
        )
        for severity in ("critical", "high", "medium", "low") * 5:
            incident(incidents, severity)
        service = DashboardService(incidents, alerts, approvals, registry, cache_seconds=0)
        service.overview()  # the first call may open the databases

        statements: list[str] = []
        for store in stores:
            event.listen(store._engine, "before_cursor_execute", lambda conn, cursor, statement, *rest: statements.append(statement))  # noqa: SLF001
        overview = service.overview()
        assert overview.incidents.active == 20 and overview.incidents.active_by_severity.total == 20
        assert len(statements) <= MAX_STATEMENTS, f"{len(statements)} statements:\n" + "\n".join(statements)
    finally:
        for store in stores:
            store.close()


def test_the_overview_is_the_same_as_the_numbers_of_the_lists(tmp_path: Path) -> None:
    registry = SqlRegistryStore(url(tmp_path, "r"))
    incidents = SqlIncidentStore(url(tmp_path, "i"))
    alerts = SqlAlertStore(url(tmp_path, "a"))
    approvals = SqlApprovalStore(url(tmp_path, "p"))
    try:
        registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
        for severity in ("critical", "medium", "medium"):
            incident(incidents, severity)
        overview = DashboardService(incidents, alerts, approvals, registry, cache_seconds=0).overview()
        for severity in ("critical", "high", "medium", "low"):
            expected = incidents.list_incidents(status=IncidentStatus.OPEN, severity=severity, limit=1).total
            assert getattr(overview.incidents.active_by_severity, severity) == expected
        assert overview.registry.clusters == len(registry.list_clusters()) == 1
    finally:
        for store in (registry, incidents, alerts, approvals):
            store.close()
