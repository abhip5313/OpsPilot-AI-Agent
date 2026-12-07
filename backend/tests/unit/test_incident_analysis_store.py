"""Unit tests for keeping root cause analyses with an incident (real SQLite file)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from app.incidents.models import IncidentCreate, IncidentUpdate, NewAnalysis
from app.incidents.store import SqlIncidentStore
from tests.unit.test_incident_correlation import make_trigger, oom

MISSING = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlIncidentStore]:
    opened = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
    yield opened
    opened.close()


def new_incident(store: SqlIncidentStore) -> str:
    return store.create(
        IncidentCreate(title="Container crash loop", application_id="shop-api", environment="production")
    ).id


def analysis(**overrides: object) -> NewAnalysis:
    fields: dict[str, object] = {
        "trigger": "manual",
        "status": "problem_found",
        "root_cause_id": "oom_killed",
        "confidence": "high",
        "summary": "Out of memory",
        "diagnosis": {"root_cause": {"id": "oom_killed"}, "remediation": [{"order": 1, "kind": "check"}]},
    }
    fields.update(overrides)
    return NewAnalysis(**fields)  # type: ignore[arg-type]


def test_an_analysis_is_kept_and_sets_an_empty_root_cause(store: SqlIncidentStore) -> None:
    incident_id = new_incident(store)
    saved = store.save_analysis(incident_id, analysis(), "Out of memory. The container used too much memory.")
    assert saved is not None
    assert (saved.incident_id, saved.status, saved.root_cause_id, saved.confidence) == (incident_id, "problem_found", "oom_killed", "high")
    assert saved.diagnosis == {"root_cause": {"id": "oom_killed"}, "remediation": [{"order": 1, "kind": "check"}]}
    incident = store.get(incident_id)
    assert incident is not None and incident.root_cause == "Out of memory. The container used too much memory."


def test_a_root_cause_written_by_a_person_is_never_replaced(store: SqlIncidentStore) -> None:
    incident_id = new_incident(store)
    store.update(incident_id, IncidentUpdate(root_cause="Bad deploy of version 1.4"))
    store.save_analysis(incident_id, analysis(), "Automatic guess")
    incident = store.get(incident_id)
    assert incident is not None and incident.root_cause == "Bad deploy of version 1.4"


def test_analysing_does_not_extend_the_correlation_window(store: SqlIncidentStore) -> None:
    incident_id = new_incident(store)
    before = store.get(incident_id)
    store.save_analysis(incident_id, analysis(), "Out of memory")
    after = store.get(incident_id)
    assert before is not None and after is not None and after.updated_at == before.updated_at


def test_analyses_are_listed_newest_first(store: SqlIncidentStore) -> None:
    incident_id = new_incident(store)
    first = store.save_analysis(incident_id, analysis(summary="first"))
    second = store.save_analysis(incident_id, analysis(summary="second", trigger="auto"))
    listed = store.list_analyses(incident_id)
    assert first is not None and second is not None and listed is not None
    assert [item.summary for item in listed] == ["second", "first"]
    assert [item.summary for item in store.list_analyses(incident_id, limit=1) or []] == ["second"]


def test_an_unknown_incident_and_bad_limits(store: SqlIncidentStore) -> None:
    assert store.save_analysis(MISSING, analysis()) is None
    assert store.list_analyses(MISSING) is None
    incident_id = new_incident(store)
    with pytest.raises(ValueError):
        store.list_analyses(incident_id, limit=0)
    with pytest.raises(ValueError):
        store.list_analyses(incident_id, limit=51)


def test_secrets_in_the_diagnosis_are_redacted(store: SqlIncidentStore) -> None:
    incident_id = new_incident(store)
    diagnosis = {"evidence": ["logs: db connect failed password=hunter2abc", {"nested": ["token: abcd1234efgh"]}]}
    saved = store.save_analysis(incident_id, analysis(diagnosis=diagnosis, summary="login with password=hunter2abc failed"), "password=hunter2abc")
    assert saved is not None and saved.diagnosis is not None
    text = str(saved.diagnosis) + saved.summary
    assert "hunter2abc" not in text and "abcd1234efgh" not in text and "[REDACTED]" in text
    incident = store.get(incident_id)
    assert incident is not None and incident.root_cause is not None and "hunter2abc" not in incident.root_cause


def test_a_failed_analysis_is_kept_with_its_reason(store: SqlIncidentStore) -> None:
    incident_id = new_incident(store)
    saved = store.save_analysis(incident_id, NewAnalysis(trigger="auto", status="failed", summary="No kubeconfig", error="cluster_not_configured"))
    assert saved is not None and saved.diagnosis is None and saved.error == "cluster_not_configured"
    incident = store.get(incident_id)
    assert incident is not None and incident.root_cause is None


def test_record_event_tells_whether_a_new_problem_arrived(store: SqlIncidentStore) -> None:
    first = store.record_event(make_trigger(event_id="e-1"), 900)
    same = store.record_event(make_trigger(event_id="e-2"), 900)
    new = store.record_event(oom("e-3"), 900)
    assert (first.new_problem, same.new_problem, new.new_problem) == (True, False, True)