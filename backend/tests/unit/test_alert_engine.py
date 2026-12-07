"""Tests for the engine with the severity policy and alerts (fake notifier, real SQLite files)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.alerts.models import Alert
from app.alerts.service import AlertService
from app.alerts.store import SqlAlertStore
from app.events.models import EventSource
from app.incidents.engine import IncidentEngine
from app.incidents.store import SqlIncidentStore
from app.registry.models import ApplicationCreate, ClusterCreate
from app.registry.store import SqlRegistryStore
from tests.unit.test_incident_engine import make_event


class Recorder:
    name = "recorder"

    def __init__(self) -> None:
        self.sent: list[Alert] = []

    def send(self, alert: Alert) -> None:
        self.sent.append(alert)


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[SqlRegistryStore]:
    opened = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
    opened.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
    for application_id, environment in (("prod-app", "production"), ("stage-app", "staging"), ("dev-app", "development")):
        opened.create_application(
            ApplicationCreate(
                id=application_id,
                name=application_id,
                environment=environment,  # type: ignore[arg-type]
                cluster_id="kind-local",
                namespace="shop",
            )
        )
    yield opened
    opened.close()


@pytest.fixture
def incidents(tmp_path: Path) -> Iterator[SqlIncidentStore]:
    opened = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
    yield opened
    opened.close()


@pytest.fixture
def alerts(tmp_path: Path) -> Iterator[SqlAlertStore]:
    opened = SqlAlertStore(f"sqlite:///{(tmp_path / 'alerts.db').as_posix()}")
    yield opened
    opened.close()


def make_engine(
    incidents: SqlIncidentStore, registry: SqlRegistryStore, alerts: Any, **kwargs: Any
) -> IncidentEngine:
    return IncidentEngine(incidents, registry, window_seconds=900, alerts=alerts, **kwargs)


def crash_loop(application_id: str, **data: Any) -> Any:
    base = {"namespace": "shop", "pod": "p-1", "container": "api", "restart_count": 4, "reason": "CrashLoopBackOff"}
    base.update(data)
    return make_event("k8s.crash_loop_back_off", application_id=application_id, **base)


def unhealthy(application_id: str) -> Any:
    return make_event("docker.container_unhealthy", EventSource.DOCKER, application_id=application_id, container="web")


def oom(application_id: str) -> Any:
    return make_event(
        "k8s.container_oom_killed",
        application_id=application_id,
        namespace="shop",
        pod="p-1",
        container="api",
        restart_count=4,
        exit_code=137,
    )


def service(alerts: SqlAlertStore) -> tuple[AlertService, Recorder]:
    recorder = Recorder()
    return AlertService(alerts, [recorder], "high"), recorder


def test_a_production_crash_loop_is_critical_and_alerts(
    incidents: SqlIncidentStore, registry: SqlRegistryStore, alerts: SqlAlertStore
) -> None:
    alert_service, recorder = service(alerts)
    outcome = make_engine(incidents, registry, alert_service).handle(crash_loop("prod-app"))
    assert outcome.action == "opened" and outcome.incident_id is not None
    incident = incidents.get(outcome.incident_id)
    assert incident is not None and incident.severity == "critical"
    page = alerts.list_alerts()
    assert page.total == 1 and (page.items[0].severity, page.items[0].kind) == ("critical", "incident_opened")
    assert page.items[0].incident_id == outcome.incident_id and len(recorder.sent) == 1


def test_a_development_problem_is_lower_and_does_not_alert(
    incidents: SqlIncidentStore, registry: SqlRegistryStore, alerts: SqlAlertStore
) -> None:
    alert_service, recorder = service(alerts)
    outcome = make_engine(incidents, registry, alert_service).handle(crash_loop("dev-app"))
    assert outcome.incident_id is not None
    incident = incidents.get(outcome.incident_id)
    assert incident is not None and incident.severity == "medium"
    assert alerts.list_alerts().total == 0 and recorder.sent == []


def test_many_restarts_raise_the_severity(
    incidents: SqlIncidentStore, registry: SqlRegistryStore, alerts: SqlAlertStore
) -> None:
    outcome = make_engine(incidents, registry, None).handle(crash_loop("stage-app", restart_count=25))
    assert outcome.incident_id is not None
    incident = incidents.get(outcome.incident_id)
    assert incident is not None and incident.severity == "critical"


def test_the_policy_can_be_switched_off(
    incidents: SqlIncidentStore, registry: SqlRegistryStore, alerts: SqlAlertStore
) -> None:
    outcome = make_engine(incidents, registry, None, severity_policy=False).handle(crash_loop("prod-app", restart_count=25))
    assert outcome.incident_id is not None
    incident = incidents.get(outcome.incident_id)
    assert incident is not None and incident.severity == "high"


def test_a_repeated_event_does_not_alert_again(
    incidents: SqlIncidentStore, registry: SqlRegistryStore, alerts: SqlAlertStore
) -> None:
    alert_service, recorder = service(alerts)
    engine = make_engine(incidents, registry, alert_service)
    engine.handle(crash_loop("prod-app"))
    engine.handle(crash_loop("prod-app"))
    assert alerts.list_alerts().total == 1 and len(recorder.sent) == 1


def test_a_higher_severity_in_an_open_incident_alerts_again(
    incidents: SqlIncidentStore, registry: SqlRegistryStore, alerts: SqlAlertStore
) -> None:
    alert_service, recorder = service(alerts)
    engine = make_engine(incidents, registry, alert_service)
    first = engine.handle(unhealthy("stage-app"))  # medium: below the minimum
    assert first.action == "opened" and alerts.list_alerts().total == 0
    second = engine.handle(oom("stage-app"))  # high: the incident goes up
    assert (second.action, second.incident_id) == ("correlated", first.incident_id)
    page = alerts.list_alerts()
    assert page.total == 1 and (page.items[0].kind, page.items[0].severity) == ("severity_raised", "high")
    assert "medium" in page.items[0].message


def test_an_alert_problem_never_stops_the_event(
    incidents: SqlIncidentStore, registry: SqlRegistryStore
) -> None:
    class ExplodingAlerts:
        def notify(self, recorded: object) -> None:
            raise RuntimeError("boom")

    outcome = make_engine(incidents, registry, ExplodingAlerts()).handle(crash_loop("prod-app"))
    assert outcome.action == "opened"
    assert incidents.list_incidents().total == 1


def test_the_alert_is_sent_before_the_analysis(
    incidents: SqlIncidentStore, registry: SqlRegistryStore, alerts: SqlAlertStore
) -> None:
    order: list[str] = []

    class Alerts:
        def notify(self, recorded: object) -> None:
            order.append("alert")

    class Analyzer:
        def analyze_automatically(self, incident_id: str) -> None:
            order.append("analysis")

    make_engine(incidents, registry, Alerts(), analyzer=Analyzer()).handle(crash_loop("prod-app"))
    assert order == ["alert", "analysis"]


def test_the_incident_store_tells_when_the_severity_goes_up(incidents: SqlIncidentStore) -> None:
    from tests.unit.test_incident_correlation import make_trigger, oom as oom_trigger

    first = incidents.record_event(make_trigger(severity="medium"), 900)
    assert (first.created, first.severity_raised, first.previous_severity) == (True, False, None)
    raised = incidents.record_event(oom_trigger("e-2"), 900)
    assert (raised.severity_raised, raised.previous_severity, raised.incident.severity) == (True, "medium", "critical")
    lower = incidents.record_event(make_trigger(event_id="e-3", severity="low"), 900)
    assert lower.severity_raised is False and lower.incident.severity == "critical"