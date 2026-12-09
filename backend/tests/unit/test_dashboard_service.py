"""Dashboard summaries built from real SQLite stores (Module 5, Step 46)."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from app.alerts.models import NewAlert
from app.alerts.store import SqlAlertStore
from app.approvals.models import NewApproval
from app.approvals.store import SqlApprovalStore
from app.dashboard import service as service_module
from app.dashboard.service import DashboardService
from app.incidents.models import IncidentCreate, IncidentStatus, IncidentUpdate
from app.incidents.store import SqlIncidentStore
from app.registry.models import ApplicationCreate, ApplicationUpdate, ClusterCreate
from app.registry.store import SqlRegistryStore

INCIDENT_A = "11111111-1111-4111-8111-111111111111"


@dataclass
class Env:
    service: DashboardService
    incidents: SqlIncidentStore
    alerts: SqlAlertStore
    approvals: SqlApprovalStore
    registry: SqlRegistryStore

    def incident(self, application: str = "shop-api", severity: str = "medium", **fields: Any) -> str:
        data: dict[str, Any] = {
            "title": "Container crash loop",
            "application_id": application,
            "environment": "production",
            "namespace": "shop",
            "severity": severity,
        }
        data.update(fields)
        return self.incidents.create(IncidentCreate(**data)).id

    def alert(self, severity: str = "high", **fields: Any) -> str:
        data: dict[str, Any] = {
            "incident_id": INCIDENT_A,
            "application_id": "shop-api",
            "environment": "production",
            "severity": severity,
            "kind": "incident_opened",
            "title": "Crash loop",
            "message": "A new incident was opened",
        }
        data.update(fields)
        saved = self.alerts.save(NewAlert(**data))
        assert saved is not None
        return saved.id


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def make_env(tmp_path: Path, request: pytest.FixtureRequest):  # type: ignore[no-untyped-def]
    def build(cache_seconds: float = 0.0, clock: Clock | None = None) -> Env:
        def url(name: str) -> str:
            return f"sqlite:///{(tmp_path / (name + '.db')).as_posix()}"

        registry = SqlRegistryStore(url("registry"))
        registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
        for app_id, environment in (("shop-api", "production"), ("shop-web", "production"), ("shop-test", "staging")):
            registry.create_application(
                ApplicationCreate(id=app_id, name=app_id, environment=environment, cluster_id="kind-local", namespace="shop")
            )
        incidents = SqlIncidentStore(url("incidents"))
        alerts = SqlAlertStore(url("alerts"))
        approvals = SqlApprovalStore(url("approvals"), ttl_seconds=3600, valid_seconds=1800)
        for store in (registry, incidents, alerts, approvals):
            request.addfinalizer(store.close)
        kwargs: dict[str, Any] = {"cache_seconds": cache_seconds}
        if clock is not None:
            kwargs["clock"] = clock
        return Env(DashboardService(incidents, alerts, approvals, registry, **kwargs), incidents, alerts, approvals, registry)

    return build


def test_an_empty_system_is_healthy(make_env) -> None:  # type: ignore[no-untyped-def]
    overview = make_env().service.overview()
    assert overview.health == "healthy"
    assert overview.incidents.active == 0 and overview.alerts.new == 0 and overview.approvals.pending == 0
    assert overview.registry.model_dump() == {"applications_total": 3, "applications_active": 3, "clusters": 1}
    assert overview.recent_incidents == []


def test_the_overview_counts_incidents_alerts_and_approvals(make_env) -> None:  # type: ignore[no-untyped-def]
    env = make_env()
    env.incident("shop-api", "critical")
    second = env.incident("shop-web", "medium")
    env.incidents.update(second, IncidentUpdate(status=IncidentStatus.INVESTIGATING))
    done = env.incident("shop-web", "low")
    env.incidents.update(done, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Restarted"))
    seen = env.alert("high")
    env.alert("critical", incident_id="22222222-2222-4222-8222-222222222222")
    env.alerts.acknowledge(seen)
    env.approvals.create(
        NewApproval(
            incident_id=INCIDENT_A,
            application_id="shop-api",
            environment="production",
            cluster_id="kind-local",
            namespace="shop",
            action_type="rollout_restart",
            deployment="shop-api",
            reason="Stuck after a bad config",
            requested_by="carol",
        )
    )

    overview = env.service.overview()

    assert overview.health == "critical"
    assert (overview.incidents.open, overview.incidents.investigating, overview.incidents.resolved, overview.incidents.active) == (1, 1, 1, 2)
    assert overview.incidents.active_by_severity.model_dump() == {"critical": 1, "high": 0, "medium": 1, "low": 0}
    assert overview.alerts.new == 1 and overview.alerts.new_by_severity.critical == 1  # the high alert was acknowledged
    assert overview.approvals.pending == 1
    assert len(overview.recent_incidents) == 3 and overview.recent_incidents[0].id == done  # newest first


def test_active_incidents_without_a_critical_one_are_degraded_and_a_resolved_one_is_healthy(make_env) -> None:  # type: ignore[no-untyped-def]
    env = make_env()
    incident = env.incident("shop-api", "high")
    assert env.service.overview().health == "degraded"
    env.incidents.update(incident, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Fixed by restart"))
    assert env.service.overview().health == "healthy"


def test_the_version_changes_with_the_data_but_not_with_the_time(make_env) -> None:  # type: ignore[no-untyped-def]
    env = make_env()
    first = env.service.overview()
    again = env.service.overview()
    assert first.version == again.version  # nothing changed (generated_at is not part of the version)
    incident = env.incident("shop-api", "low")
    created = env.service.overview()
    assert created.version != first.version
    env.incidents.update(incident, IncidentUpdate(severity="high"))
    assert env.service.overview().version != created.version  # a change inside an incident counts too


def test_the_overview_is_cached_for_a_short_time(make_env) -> None:  # type: ignore[no-untyped-def]
    clock = Clock()
    env = make_env(cache_seconds=5.0, clock=clock)
    first = env.service.overview()
    env.incident("shop-api", "critical")
    assert env.service.overview() is first  # same answer inside the cache time
    clock.now += 6
    assert env.service.overview().health == "critical"


def test_each_application_gets_its_own_state(make_env) -> None:  # type: ignore[no-untyped-def]
    env = make_env()
    env.incident("shop-api", "critical")
    env.incident("shop-api", "low")
    web = env.incident("shop-web", "medium", title="Slow responses")
    env.registry.update_application("shop-test", ApplicationUpdate(active=False))

    page = env.service.applications()
    states = {item.id: item for item in page.items}

    assert page.total == 3 and page.truncated is False
    assert (states["shop-api"].state, states["shop-api"].active_incidents, states["shop-api"].highest_severity) == ("critical", 2, "critical")
    assert (states["shop-web"].state, states["shop-web"].latest_incident.id) == ("degraded", web)  # type: ignore[union-attr]
    assert (states["shop-test"].state, states["shop-test"].active_incidents) == ("inactive", 0)


def test_a_resolved_incident_does_not_count_and_the_environment_filter_works(make_env) -> None:  # type: ignore[no-untyped-def]
    env = make_env()
    incident = env.incident("shop-api", "critical")
    env.incidents.update(incident, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Restarted"))
    page = env.service.applications()
    assert {item.id: item.state for item in page.items}["shop-api"] == "healthy"
    only_staging = env.service.applications("staging")
    assert [item.id for item in only_staging.items] == ["shop-test"]


def test_the_application_list_says_when_a_safety_limit_cut_the_data(
    make_env, monkeypatch: pytest.MonkeyPatch  # type: ignore[no-untyped-def]
) -> None:
    env = make_env()
    monkeypatch.setattr(service_module, "PAGE", 2)
    monkeypatch.setattr(service_module, "MAX_ACTIVE_INCIDENTS_SCANNED", 2)
    env.incident("shop-api", "low")
    env.incident("shop-api", "low")
    assert env.service.applications().truncated is False  # exactly at the limit, nothing left out
    env.incident("shop-web", "low")
    assert env.service.applications().truncated is True


def test_numbers_that_disagree_because_of_a_change_in_between_are_read_again(
    make_env, monkeypatch: pytest.MonkeyPatch  # type: ignore[no-untyped-def]
) -> None:
    env = make_env()
    real = env.incidents.list_incidents
    calls = {"count": 0}

    def list_with_a_change_in_between(*args: Any, **kwargs: Any) -> Any:
        calls["count"] += 1
        if calls["count"] == 4:  # the first severity count: an incident appears after "open" was counted as 0
            env.incident("shop-api", "critical")
        return real(*args, **kwargs)

    monkeypatch.setattr(env.incidents, "list_incidents", list_with_a_change_in_between)
    overview = env.service.overview()
    assert overview.incidents.open == 1 and overview.incidents.active == overview.incidents.active_by_severity.total == 1
