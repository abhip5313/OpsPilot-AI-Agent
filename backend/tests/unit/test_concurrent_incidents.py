"""Events of many applications at the same time (Step 43).

Everything is real except Redis (fakeredis) and the cluster: one SQLite file shared by all stores like in production,
the event pool, the incident engine, the background runner, the alert service and the audit log copy.
"""

import random
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import fakeredis
import pytest

from app.alerts.service import AlertService
from app.alerts.store import SqlAlertStore
from app.audit.handler import DbAuditHandler, install_audit_handler, remove_audit_handler
from app.audit.store import SqlAuditStore
from app.events.models import EventSource, OpsEvent
from app.events.pool import EventWorkerPool
from app.events.sink import RedisEventSink
from app.events.worker import EventWorker
from app.incidents.background import BackgroundRunner
from app.incidents.engine import IncidentEngine, make_incident_handler
from app.incidents.store import SqlIncidentStore
from app.registry.models import ApplicationCreate, ClusterCreate
from app.registry.store import SqlRegistryStore

APPLICATIONS = [f"shop-{number}" for number in range(8)]

# fakeredis waits for a blocking read by looping (about one CPU core for 8 idle threads), which starves the real work
# of these tests. A real Redis blocks inside the server. So the tests poll (block_seconds=0, 50 ms pause).
NO_BLOCK = 0


def problem_event(application_id: str, kind: str = "crash") -> OpsEvent:
    if kind == "crash":
        event_type = "k8s.crash_loop_back_off"
        data: dict[str, Any] = {"reason": "CrashLoopBackOff"}
    else:
        event_type = "k8s.container_oom_killed"
        data = {"exit_code": 137}
    data.update({"namespace": "shop", "pod": f"{application_id}-abc-1", "container": "api", "restart_count": 4})
    return OpsEvent(
        source=EventSource.KUBERNETES,
        event_type=event_type,
        application_id=application_id,
        environment="development",  # the registry decides
        severity_hint="error",
        dedup_key=f"test:{uuid.uuid4()}",
        data=data,
    )


class FakeAnalyzer:
    """Counts analyses, remembers which ones ran together, and can be held back for one application."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.calls: list[str] = []
        self.running: dict[str, int] = {}
        self.max_running_per_incident = 0
        self.hold: threading.Event | None = None
        self.hold_application: str | None = None
        self.held = threading.Event()
        self.owner_of: Any = lambda incident_id: None  # set by the rig: incident id -> application id

    def analyze_automatically(self, incident_id: str) -> None:
        with self.lock:
            self.calls.append(incident_id)
            self.running[incident_id] = self.running.get(incident_id, 0) + 1
            self.max_running_per_incident = max(self.max_running_per_incident, self.running[incident_id])
        application = self.owner_of(incident_id)
        try:
            if self.hold is not None and application == self.hold_application:
                self.held.set()
                self.hold.wait(15)
            else:
                time.sleep(0.01)
        finally:
            with self.lock:
                self.running[incident_id] -= 1


class Rig:
    """All parts of the pipeline, built on one database file."""

    def __init__(self, tmp_path: Path) -> None:
        url = f"sqlite:///{(tmp_path / 'opspilot-e2e.db').as_posix()}"
        self.registry = SqlRegistryStore(url)
        self.registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
        for number, application_id in enumerate(APPLICATIONS + ["slow-app"]):
            self.registry.create_application(
                ApplicationCreate(
                    id=application_id,
                    name=application_id,
                    environment="production" if number % 2 == 0 else "staging",  # type: ignore[arg-type]
                    cluster_id="kind-local",
                    namespace="shop",
                )
            )
        self.incidents = SqlIncidentStore(url)
        self.alerts_store = SqlAlertStore(url)
        self.audit = SqlAuditStore(url)
        self.audit_handler: DbAuditHandler = install_audit_handler(self.audit)
        self.analyzer = FakeAnalyzer()
        self.analyzer.owner_of = lambda incident_id: getattr(self.incidents.get(incident_id), "application_id", None)
        self.sent: list[str] = []
        self._sent_lock = threading.Lock()

        class Recorder:
            name = "recorder"

            def send(inner, alert: Any) -> None:  # noqa: N805
                with self._sent_lock:
                    self.sent.append(alert.incident_id)

        self.runner = BackgroundRunner(workers=4, max_pending=100)
        self.engine = IncidentEngine(
            self.incidents,
            self.registry,
            window_seconds=900,
            analyzer=self.analyzer,
            alerts=AlertService(self.alerts_store, [Recorder()], "low"),
            runner=self.runner,
        )
        self.client = fakeredis.FakeRedis(decode_responses=True)
        self.sink = RedisEventSink(self.client)
        self.pool = EventWorkerPool(
            EventWorker(self.client, handler=make_incident_handler(self.engine)), concurrency=8, block_seconds=NO_BLOCK
        )

    def finish(self) -> None:
        assert self.pool.wait_until_drained(30) is True
        assert self.runner.wait_idle(30) is True

    def close(self) -> None:
        self.pool.stop(10)
        self.runner.shutdown(10)
        remove_audit_handler(self.audit_handler)
        for store in (self.registry, self.incidents, self.alerts_store, self.audit):
            store.close()


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    opened = Rig(tmp_path)
    yield opened
    opened.close()


def test_events_of_many_applications_become_one_incident_each(rig: Rig) -> None:
    events = [problem_event(application, "crash" if number % 3 else "oom") for application in APPLICATIONS for number in range(6)]
    random.Random(7).shuffle(events)
    for event in events:
        assert rig.sink.publish(event) is True

    rig.pool.start()
    rig.finish()
    rig.pool.stop(10)

    page = rig.incidents.list_incidents(limit=100)
    assert page.total == len(APPLICATIONS)  # not one more, not one less
    assert sorted(item.application_id for item in page.items) == sorted(APPLICATIONS)
    for incident in page.items:
        recorded = rig.incidents.list_events(incident.id, limit=100)
        assert recorded is not None and len(recorded) == 6  # every event, none twice
        expected_environment = "production" if int(incident.application_id.split("-")[1]) % 2 == 0 else "staging"
        assert incident.environment == expected_environment  # the registry, not the event
        assert incident.namespace == "shop"
    all_events = [e.event_id for item in page.items for e in (rig.incidents.list_events(item.id, limit=100) or [])]
    assert len(all_events) == len(set(all_events)) == 6 * len(APPLICATIONS)


def test_a_burst_for_one_application_joins_one_incident(rig: Rig) -> None:
    for _ in range(40):
        rig.sink.publish(problem_event("shop-0"))
    rig.pool.start()
    rig.finish()
    rig.pool.stop(10)

    page = rig.incidents.list_incidents(limit=100)
    assert page.total == 1
    events = rig.incidents.list_events(page.items[0].id, limit=100)
    assert events is not None and len(events) == 40


def test_one_alert_per_incident_and_no_two_analyses_at_the_same_time(rig: Rig) -> None:
    for application in APPLICATIONS:
        for _ in range(5):
            rig.sink.publish(problem_event(application))
    rig.pool.start()
    rig.finish()
    rig.pool.stop(10)

    incident_ids = {item.id for item in rig.incidents.list_incidents(limit=100).items}
    assert len(incident_ids) == len(APPLICATIONS)
    alerts = rig.alerts_store.list_alerts(limit=100)
    opened = [a for a in alerts.items if a.kind == "incident_opened"]
    assert sorted(a.incident_id for a in opened) == sorted(incident_ids)  # exactly one "opened" alert per incident
    assert set(rig.sent) == incident_ids
    assert set(rig.analyzer.calls) == incident_ids  # every incident was analysed at least once
    assert rig.analyzer.max_running_per_incident == 1  # never two analyses of one incident together


def test_a_slow_analysis_does_not_delay_the_other_applications(rig: Rig) -> None:
    rig.analyzer.hold = threading.Event()
    rig.analyzer.hold_application = "slow-app"
    # the slow application first, so its analysis is already blocked when the others arrive
    rig.sink.publish(problem_event("slow-app"))
    rig.pool.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not rig.incidents.list_incidents(application_id="slow-app").items:
        time.sleep(0.02)
    assert rig.analyzer.held.wait(10)  # the analysis of slow-app now blocks one background thread

    for application in APPLICATIONS:
        for _ in range(3):
            rig.sink.publish(problem_event(application))
    assert rig.pool.wait_until_drained(30) is True  # all events recorded while the slow analysis is still running
    assert rig.incidents.list_incidents(limit=100).total == len(APPLICATIONS) + 1
    assert rig.runner.pending() >= 1  # the slow job is still running

    rig.analyzer.hold.set()
    rig.finish()
    rig.pool.stop(10)


def test_the_audit_log_copy_lost_nothing_under_concurrency(rig: Rig) -> None:
    for application in APPLICATIONS:
        for _ in range(4):
            rig.sink.publish(problem_event(application))
    rig.pool.start()
    rig.finish()
    rig.pool.stop(10)

    assert rig.audit_handler.failures == 0  # no "database is locked" in the copy of the audit records
    opened = rig.audit.list_events(event="incident_opened", limit=200)
    correlated = rig.audit.list_events(event="incident_correlated", limit=200)
    assert opened.total == len(APPLICATIONS)
    assert correlated.total == len(APPLICATIONS) * 3


def test_the_same_event_published_twice_is_processed_once(rig: Rig) -> None:
    event = problem_event("shop-1")
    assert rig.sink.publish(event) is True
    assert rig.sink.publish(event) is False  # deduplicated at the door
    rig.pool.start()
    rig.finish()
    rig.pool.stop(10)
    page = rig.incidents.list_incidents(limit=100)
    assert page.total == 1
    assert len(rig.incidents.list_events(page.items[0].id, limit=100) or []) == 1
