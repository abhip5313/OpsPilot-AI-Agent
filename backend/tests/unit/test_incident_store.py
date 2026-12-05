"""Unit tests for the incident database (real SQLAlchemy, SQLite file in a temporary folder)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from app.core.exceptions import IncidentStoreError
from app.incidents.models import IncidentCreate, IncidentStatus, IncidentUpdate
from app.incidents.store import IncidentRuleError, SqlIncidentStore


def sqlite_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def new(**overrides: object) -> IncidentCreate:
    fields: dict[str, object] = {
        "title": "demo-api keeps restarting",
        "application_id": "demo-api",
        "environment": "development",
        "severity": "high",
        "summary": "Pods restart every minute.",
        "signature_ids": ["oom_killed"],
        "findings": ["logs: Out of memory in 9 lines"],
    }
    fields.update(overrides)
    return IncidentCreate(**fields)  # type: ignore[arg-type]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlIncidentStore]:
    opened = SqlIncidentStore(sqlite_url(tmp_path / "data" / "incidents.db"))
    yield opened
    opened.close()


def test_a_new_incident_is_open_and_can_be_read_back(store: SqlIncidentStore) -> None:
    created = store.create(new(namespace="demo"))
    assert created.status == "open" and created.resolved_at is None
    assert created.created_at == created.updated_at and created.created_at.tzinfo is not None
    assert len(created.id) == 36
    assert store.get(created.id) == created
    assert (created.application_id, created.namespace, created.signature_ids) == ("demo-api", "demo", ["oom_killed"])


def test_an_unknown_incident_is_none(store: SqlIncidentStore) -> None:
    assert store.get("00000000-0000-0000-0000-000000000000") is None
    assert store.update("00000000-0000-0000-0000-000000000000", IncidentUpdate(severity="low")) is None


def test_the_database_folder_is_created(tmp_path: Path) -> None:
    path = tmp_path / "deep" / "folder" / "incidents.db"
    opened = SqlIncidentStore(sqlite_url(path))
    opened.create(new())
    opened.close()
    assert path.exists()


def test_secrets_are_redacted_before_they_are_saved(store: SqlIncidentStore) -> None:
    created = store.create(new(title="Crash with password=hunter2secret", summary="token=abcd1234efgh", findings=["secret=xyz987"]))
    saved = store.get(created.id)
    assert saved is not None
    text = " ".join([saved.title, saved.summary, *saved.findings])
    assert "hunter2secret" not in text and "abcd1234efgh" not in text and "xyz987" not in text
    assert "[REDACTED]" in saved.title
    updated = store.update(created.id, IncidentUpdate(root_cause="leaked password=topsecretvalue"))
    assert updated is not None and "topsecretvalue" not in (updated.root_cause or "")


def test_duplicate_problem_ids_are_stored_once() -> None:
    assert new(signature_ids=["oom_killed", "oom_killed", "timeout"]).signature_ids == ["oom_killed", "timeout"]


def test_list_is_newest_first_and_filters_and_pages(store: SqlIncidentStore) -> None:
    first = store.create(new(title="first incident"))
    second = store.create(new(title="second incident", application_id="other-app", severity="low"))
    third = store.create(new(title="third incident"))
    store.update(first.id, IncidentUpdate(status=IncidentStatus.INVESTIGATING))

    everything = store.list_incidents()
    assert (everything.total, everything.count) == (3, 3)
    assert [item.id for item in everything.items] == [third.id, second.id, first.id]

    assert [i.id for i in store.list_incidents(application_id="demo-api").items] == [third.id, first.id]
    assert [i.id for i in store.list_incidents(severity="low").items] == [second.id]
    assert [i.id for i in store.list_incidents(status=IncidentStatus.INVESTIGATING).items] == [first.id]
    assert store.list_incidents(application_id="nobody").total == 0

    page = store.list_incidents(limit=2, offset=1)
    assert (page.total, page.count) == (3, 2)
    assert [item.id for item in page.items] == [second.id, first.id]


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_invalid_list_input(store: SqlIncidentStore, kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        store.list_incidents(**kwargs)


def test_status_life_cycle(store: SqlIncidentStore) -> None:
    created = store.create(new())
    working = store.update(created.id, IncidentUpdate(status=IncidentStatus.INVESTIGATING, severity="critical"))
    assert working is not None and (working.status, working.severity) == ("investigating", "critical")
    assert working.updated_at >= created.updated_at and working.resolved_at is None

    with pytest.raises(IncidentRuleError, match="needs a resolution"):
        store.update(created.id, IncidentUpdate(status=IncidentStatus.RESOLVED))
    assert store.get(created.id).status == "investigating"  # type: ignore[union-attr]

    done = store.update(
        created.id, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Raised the memory limit.", root_cause="Memory limit too low")
    )
    assert done is not None and done.status == "resolved" and done.resolved_at is not None
    assert (done.resolution, done.root_cause) == ("Raised the memory limit.", "Memory limit too low")

    noted = store.update(created.id, IncidentUpdate(root_cause="Memory limit of 64Mi was too low"))
    assert noted is not None and noted.status == "resolved" and noted.resolved_at == done.resolved_at

    reopened = store.update(created.id, IncidentUpdate(status=IncidentStatus.OPEN))
    assert reopened is not None and reopened.status == "open" and reopened.resolved_at is None
    assert reopened.resolution == "Raised the memory limit."


def test_a_resolution_given_together_with_resolved_is_enough(store: SqlIncidentStore) -> None:
    created = store.create(new())
    done = store.update(created.id, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Restarted after fixing config."))
    assert done is not None and done.status == "resolved"


def test_an_empty_update_is_refused() -> None:
    with pytest.raises(ValueError):
        IncidentUpdate()


def test_similar_incidents_are_ranked_by_shared_problems(store: SqlIncidentStore) -> None:
    same_app = store.create(new(title="same app oom", signature_ids=["oom_killed"]))
    other_app = store.create(new(title="other app oom and refused", application_id="other-app", signature_ids=["oom_killed", "connection_refused"]))
    store.create(new(title="unrelated timeout", signature_ids=["timeout"]))
    store.create(new(title="no problems recorded", signature_ids=[]))
    store.update(same_app.id, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Raised the limit"))

    found = store.find_similar(["oom_killed"], application_id="demo-api", environment="development")
    assert [item.incident.id for item in found] == [same_app.id, other_app.id]
    assert found[0].score == pytest.approx(1.0)  # 0.7 + 0.2 same application + 0.1 same environment
    assert found[1].score == pytest.approx(0.7 * 0.5 + 0.1)  # half of the problems, other application, same environment
    assert found[0].reasons == [
        "same problems: oom_killed", "same application", "same environment", "has a recorded resolution"
    ]
    assert found[1].reasons == ["same problems: oom_killed", "same environment"]


def test_similar_without_application_or_environment_uses_the_problems_only(store: SqlIncidentStore) -> None:
    store.create(new(signature_ids=["oom_killed", "timeout"]))
    found = store.find_similar(["oom_killed"])
    assert len(found) == 1 and found[0].score == pytest.approx(0.35)


def test_similar_can_exclude_an_incident_and_limit_the_answer(store: SqlIncidentStore) -> None:
    ids = [store.create(new(title=f"oom number {number}")).id for number in range(4)]
    assert [item.incident.id for item in store.find_similar(["oom_killed"], exclude_id=ids[3])][0] == ids[2]
    assert len(store.find_similar(["oom_killed"], limit=2)) == 2
    assert store.find_similar([]) == []


@pytest.mark.parametrize("limit", [0, 11])
def test_invalid_similar_limit(store: SqlIncidentStore, limit: int) -> None:
    with pytest.raises(ValueError):
        store.find_similar(["oom_killed"], limit=limit)


def test_the_history_survives_reopening(tmp_path: Path) -> None:
    url = sqlite_url(tmp_path / "incidents.db")
    first = SqlIncidentStore(url)
    created = first.create(new())
    first.close()
    second = SqlIncidentStore(url)
    try:
        assert second.get(created.id) == created
    finally:
        second.close()


def test_in_memory_database_works() -> None:
    opened = SqlIncidentStore("sqlite://")
    try:
        created = opened.create(new())
        assert opened.get(created.id) is not None
    finally:
        opened.close()


@pytest.mark.parametrize("url", ["", "mysql://u:p@h/db", "sqlite:", "postgresql://u:p@h/db", "http://x"])
def test_unsupported_database_urls_are_refused(url: str) -> None:
    with pytest.raises(ValueError, match="DATABASE_URL"):
        SqlIncidentStore(url)


def test_a_database_that_cannot_be_opened_is_an_incident_store_error(tmp_path: Path) -> None:
    broken = SqlIncidentStore(sqlite_url(tmp_path))  # a folder, not a database file
    try:
        with pytest.raises(IncidentStoreError):
            broken.get("00000000-0000-0000-0000-000000000000")
    finally:
        broken.close()