"""Unit tests for keeping executions (real SQLite file)."""

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.audit.store import SqlAuditStore
from app.remediation.models import NewExecution
from app.remediation.store import SqlExecutionStore

INCIDENT_A = "11111111-1111-4111-8111-111111111111"
INCIDENT_B = "22222222-2222-4222-8222-222222222222"
APPROVAL_A = "33333333-3333-4333-8333-333333333333"
APPROVAL_B = "44444444-4444-4444-8444-444444444444"
MISSING = "00000000-0000-0000-0000-000000000000"
T0 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite:///{(tmp_path / 'executions.db').as_posix()}"


@pytest.fixture
def store(db_url: str) -> Iterator[SqlExecutionStore]:
    opened = SqlExecutionStore(db_url)
    yield opened
    opened.close()


@pytest.fixture
def audit(db_url: str) -> Iterator[SqlAuditStore]:
    opened = SqlAuditStore(db_url)
    yield opened
    opened.close()


def new_execution(**overrides: Any) -> NewExecution:
    fields: dict[str, Any] = {
        "mode": "execute",
        "status": "succeeded",
        "code": None,
        "message": "The rollout restart was started.",
        "approval_id": APPROVAL_A,
        "incident_id": INCIDENT_A,
        "application_id": "demo-api",
        "cluster_id": "kind-local",
        "namespace": "demo",
        "action_type": "rollout_restart",
        "deployment": "demo-api",
        "executed_by": "alice",
        "restarted_at": "2026-12-06T10:00:00+00:00",
        "before": {"name": "demo-api", "desired_replicas": 2},
        "started_at": T0,
        "finished_at": T0 + timedelta(seconds=2),
    }
    fields.update(overrides)
    return NewExecution(**fields)


def test_an_attempt_is_kept_with_its_audit_record(store: SqlExecutionStore, audit: SqlAuditStore) -> None:
    saved = store.record(new_execution())
    assert (saved.status, saved.mode, saved.executed_by, saved.deployment) == ("succeeded", "execute", "alice", "demo-api")
    assert saved.before == {"name": "demo-api", "desired_replicas": 2} and saved.finished_at == T0 + timedelta(seconds=2)
    assert store.get(saved.id) == saved
    assert store.get(MISSING) is None
    entry = audit.list_events(event="execution_succeeded").items[0]
    assert entry.actor == "alice" and entry.incident_id == INCIDENT_A and entry.application_id == "demo-api"
    assert entry.details["execution_id"] == saved.id and entry.details["deployment"] == "demo-api"


def test_a_refusal_is_kept_too(store: SqlExecutionStore, audit: SqlAuditStore) -> None:
    saved = store.record(
        new_execution(status="refused", code="approval_used", message="The approval is used.", restarted_at=None, before=None)
    )
    assert saved.status == "refused" and saved.code == "approval_used" and saved.before is None
    assert audit.list_events(event="execution_refused").items[0].details["code"] == "approval_used"


def test_secrets_are_redacted(store: SqlExecutionStore) -> None:
    saved = store.record(new_execution(message="login failed password=hunter2abc", before={"note": "token: abcd1234efgh"}))
    assert "hunter2abc" not in saved.message and "abcd1234efgh" not in str(saved.before)


def test_attempts_are_listed_newest_first_with_filters_and_pages(store: SqlExecutionStore) -> None:
    first = store.record(new_execution(mode="dry_run", status="dry_run_ok"))
    second = store.record(new_execution(approval_id=APPROVAL_B, incident_id=INCIDENT_B, application_id="demo-web"))
    third = store.record(new_execution(status="refused", code="cooldown"))

    def ids(**filters: Any) -> list[str]:
        return [item.id for item in store.list_executions(**filters).items]

    assert ids() == [third.id, second.id, first.id]
    assert ids(approval_id=APPROVAL_A) == [third.id, first.id]
    assert ids(incident_id=INCIDENT_B) == [second.id]
    assert ids(application_id="demo-web") == [second.id]
    assert ids(status="refused") == [third.id]
    assert ids(mode="dry_run") == [first.id]
    page = store.list_executions(limit=2, offset=1)
    assert (page.total, page.count, [item.id for item in page.items]) == (3, 2, [second.id, first.id])
    for limit, offset in ((0, 0), (101, 0), (10, -1)):
        with pytest.raises(ValueError):
            store.list_executions(limit=limit, offset=offset)


def test_the_last_real_restart_of_a_deployment_is_found(store: SqlExecutionStore) -> None:
    assert store.last_success_at("kind-local", "demo", "demo-api") is None
    store.record(new_execution(mode="dry_run", status="dry_run_ok", finished_at=T0 + timedelta(minutes=9)))
    store.record(new_execution(status="failed", code="apply_failed", finished_at=T0 + timedelta(minutes=8)))
    store.record(new_execution(status="refused", code="cooldown", finished_at=T0 + timedelta(minutes=7)))
    store.record(new_execution(finished_at=T0 + timedelta(minutes=1)))
    store.record(new_execution(finished_at=T0 + timedelta(minutes=5)))
    assert store.last_success_at("kind-local", "demo", "demo-api") == T0 + timedelta(minutes=5)
    assert store.last_success_at("kind-local", "demo", "demo-web") is None
    assert store.last_success_at("kind-local", "other", "demo-api") is None
    assert store.last_success_at("other", "demo", "demo-api") is None