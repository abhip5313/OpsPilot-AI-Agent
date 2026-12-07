"""Unit tests for recording events into incidents (real SQLAlchemy, SQLite file in a temporary folder)."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app.incidents.models import IncidentStatus, IncidentTrigger, IncidentUpdate
from app.incidents.store import IncidentRow, SqlIncidentStore

WINDOW = 900


def make_trigger(**overrides: Any) -> IncidentTrigger:
    fields: dict[str, Any] = {
        "event_id": "e-1",
        "event_type": "k8s.crash_loop_back_off",
        "source": "kubernetes",
        "application_id": "shop-api",
        "environment": "production",
        "namespace": "shop",
        "signature_id": "crash_loop",
        "cause_rank": 0,
        "severity": "high",
        "title": "Container crash loop in shop-api",
        "finding": "kubernetes: container api in pod shop-api-1 is in CrashLoopBackOff",
    }
    fields.update(overrides)
    return IncidentTrigger(**fields)


def oom(event_id: str = "e-2", **overrides: Any) -> IncidentTrigger:
    fields: dict[str, Any] = {
        "event_id": event_id,
        "event_type": "k8s.container_oom_killed",
        "signature_id": "oom_killed",
        "cause_rank": 3,
        "severity": "critical",
        "title": "Out of memory in shop-api",
        "finding": "kubernetes: container api in pod shop-api-1 was OOMKilled",
    }
    fields.update(overrides)
    return make_trigger(**fields)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlIncidentStore]:
    opened = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
    yield opened
    opened.close()


def test_the_first_event_opens_an_incident(store: SqlIncidentStore) -> None:
    recorded = store.record_event(make_trigger(), WINDOW)
    incident = recorded.incident
    assert (recorded.created, recorded.duplicate, recorded.event_count) == (True, False, 1)
    assert (incident.status, incident.severity, incident.namespace) == ("open", "high", "shop")
    assert incident.signature_ids == ["crash_loop"] and len(incident.findings) == 1
    assert incident.title == "Container crash loop in shop-api"


def test_a_later_event_joins_the_open_incident(store: SqlIncidentStore) -> None:
    first = store.record_event(make_trigger(), WINDOW)
    second = store.record_event(oom(), WINDOW)
    incident = second.incident
    assert (second.created, second.event_count) == (False, 2)
    assert incident.id == first.incident.id
    assert incident.signature_ids == ["crash_loop", "oom_killed"] and len(incident.findings) == 2
    assert incident.severity == "critical"  # raised
    assert incident.title == "Out of memory in shop-api"  # the cause replaces the symptom in the title
    assert store.list_incidents().total == 1


def test_a_weaker_event_changes_neither_title_nor_severity(store: SqlIncidentStore) -> None:
    store.record_event(oom("e-1"), WINDOW)
    incident = store.record_event(make_trigger(event_id="e-2"), WINDOW).incident
    assert incident.title == "Out of memory in shop-api" and incident.severity == "critical"
    assert incident.signature_ids == ["oom_killed", "crash_loop"]


def test_the_same_problem_twice_adds_no_duplicate_text(store: SqlIncidentStore) -> None:
    store.record_event(make_trigger(event_id="e-1"), WINDOW)
    recorded = store.record_event(make_trigger(event_id="e-2"), WINDOW)
    assert recorded.event_count == 2
    assert recorded.incident.signature_ids == ["crash_loop"] and len(recorded.incident.findings) == 1


def test_another_application_or_environment_gets_its_own_incident(store: SqlIncidentStore) -> None:
    first = store.record_event(make_trigger(), WINDOW).incident
    other_app = store.record_event(make_trigger(event_id="e-2", application_id="other-app"), WINDOW)
    other_env = store.record_event(make_trigger(event_id="e-3", environment="staging"), WINDOW)
    assert other_app.created and other_env.created
    assert len({first.id, other_app.incident.id, other_env.incident.id}) == 3


def test_a_resolved_incident_is_not_reused(store: SqlIncidentStore) -> None:
    first = store.record_event(make_trigger(), WINDOW).incident
    store.update(first.id, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Raised the memory limit"))
    second = store.record_event(make_trigger(event_id="e-2"), WINDOW)
    assert second.created and second.incident.id != first.id


def test_an_incident_under_investigation_still_takes_events(store: SqlIncidentStore) -> None:
    first = store.record_event(make_trigger(), WINDOW).incident
    store.update(first.id, IncidentUpdate(status=IncidentStatus.INVESTIGATING))
    second = store.record_event(oom(), WINDOW)
    assert not second.created and second.incident.id == first.id and second.incident.status == "investigating"


def test_an_incident_that_was_quiet_for_longer_than_the_window_is_not_reused(store: SqlIncidentStore) -> None:
    first = store.record_event(make_trigger(), WINDOW).incident
    with store._sessions.begin() as session:  # noqa: SLF001 - the test moves the clock of one row
        row = session.scalars(select(IncidentRow).where(IncidentRow.id == first.id)).one()
        row.updated_at = datetime.now(timezone.utc) - timedelta(hours=2)
    second = store.record_event(make_trigger(event_id="e-2"), WINDOW)
    assert second.created and second.incident.id != first.id


def test_the_same_event_twice_changes_nothing(store: SqlIncidentStore) -> None:
    first = store.record_event(make_trigger(), WINDOW)
    again = store.record_event(make_trigger(), WINDOW)
    assert again.duplicate and not again.created and again.event_count == 1
    assert again.incident.id == first.incident.id and again.incident.updated_at == first.incident.updated_at
    assert store.list_incidents().total == 1


def test_signatures_and_findings_are_capped(store: SqlIncidentStore) -> None:
    for number in range(25):
        recorded = store.record_event(
            make_trigger(event_id=f"e-{number}", signature_id=f"sig_{number}", finding=f"finding number {number}"), WINDOW
        )
    assert recorded.event_count == 25
    assert len(recorded.incident.signature_ids) == 10 and len(recorded.incident.findings) == 20


def test_the_events_of_an_incident_are_listed_oldest_first(store: SqlIncidentStore) -> None:
    incident = store.record_event(make_trigger(), WINDOW).incident
    store.record_event(oom(), WINDOW)
    events = store.list_events(incident.id)
    assert events is not None
    assert [(e.event_id, e.signature_id, e.cause_rank) for e in events] == [("e-1", "crash_loop", 0), ("e-2", "oom_killed", 3)]
    assert store.list_events("00000000-0000-0000-0000-000000000000") is None
    with pytest.raises(ValueError):
        store.list_events(incident.id, limit=0)


def test_the_window_must_be_reasonable(store: SqlIncidentStore) -> None:
    with pytest.raises(ValueError):
        store.record_event(make_trigger(), 10)
    with pytest.raises(ValueError):
        store.record_event(make_trigger(), 100_000)


def test_events_recorded_at_the_same_time_never_open_two_incidents(store: SqlIncidentStore) -> None:
    def record(number: int) -> tuple[str, bool]:
        recorded = store.record_event(make_trigger(event_id=f"e-{number}"), WINDOW)
        return recorded.incident.id, recorded.created

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(record, range(24)))
    assert len({incident_id for incident_id, _ in results}) == 1
    assert sum(1 for _, created in results if created) == 1
    page = store.list_incidents()
    assert page.total == 1
    events = store.list_events(page.items[0].id, limit=200)
    assert events is not None and len(events) == 24