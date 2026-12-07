"""Tests for the verification database (real SQLite files)."""

import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from app.audit.store import SqlAuditStore
from app.verification.models import NewVerification
from app.verification.store import SqlVerificationStore

NOW = datetime(2026, 12, 6, 10, 5, tzinfo=timezone.utc)
INCIDENT = "11111111-1111-4111-8111-111111111111"
OTHER_INCIDENT = "22222222-2222-4222-8222-222222222222"


def new(**overrides: Any) -> NewVerification:
    fields: dict[str, Any] = {
        "execution_id": str(uuid.uuid4()),
        "approval_id": str(uuid.uuid4()),
        "incident_id": INCIDENT,
        "application_id": "demo-api",
        "cluster_id": "kind-local",
        "namespace": "demo",
        "deployment": "demo-api",
        "verified_by": "alice",
        "verdict": "resolved",
        "message": "The rollout is complete.",
        "attempts": 1,
        "incident_resolved": True,
        "observation": {"verdict": "resolved", "pods": []},
        "started_at": NOW,
        "finished_at": NOW,
    }
    fields.update(overrides)
    return NewVerification(**fields)


@pytest.fixture
def stores(tmp_path: Path) -> Iterator[tuple[SqlVerificationStore, SqlAuditStore]]:
    url = f"sqlite:///{(tmp_path / 'ops.db').as_posix()}"
    store, audit = SqlVerificationStore(url), SqlAuditStore(url)
    yield store, audit
    store.close()
    audit.close()


def test_a_verification_is_saved_and_read_back(stores: tuple[SqlVerificationStore, SqlAuditStore]) -> None:
    store, _ = stores
    saved = store.record(new())
    assert store.get(saved.id) == saved
    assert (saved.verdict, saved.attempts, saved.incident_resolved, saved.observation) == (
        "resolved",
        1,
        True,
        {"verdict": "resolved", "pods": []},
    )
    assert saved.started_at.tzinfo is not None
    assert store.get("00000000-0000-0000-0000-000000000000") is None


def test_every_verification_has_its_audit_record(stores: tuple[SqlVerificationStore, SqlAuditStore]) -> None:
    store, audit = stores
    saved = store.record(new(verdict="not_resolved", incident_resolved=False))
    page = audit.list_events(event="verification_not_resolved")
    assert page.total == 1
    entry = page.items[0]
    assert entry.actor == "alice" and entry.incident_id == INCIDENT and entry.application_id == "demo-api"
    assert entry.details["verification_id"] == saved.id and entry.details["incident_resolved"] is False


def test_secrets_in_the_message_and_the_observation_are_redacted(
    stores: tuple[SqlVerificationStore, SqlAuditStore],
) -> None:
    store, _ = stores
    saved = store.record(new(message="failed, token=abc123secretvalue", observation={"note": "password=hunter22"}))
    assert "abc123secretvalue" not in saved.message and "[REDACTED]" in saved.message
    assert saved.observation is not None and "hunter22" not in str(saved.observation)


def test_the_list_is_newest_first_and_can_be_filtered(stores: tuple[SqlVerificationStore, SqlAuditStore]) -> None:
    store, _ = stores
    first = store.record(new(verdict="pending", incident_resolved=False))
    second = store.record(new(verdict="resolved"))
    third = store.record(new(incident_id=OTHER_INCIDENT, application_id="demo-web", verdict="unknown", incident_resolved=False))
    everything = store.list_verifications()
    assert everything.total == 3 and [item.id for item in everything.items] == [third.id, second.id, first.id]
    assert store.list_verifications(incident_id=INCIDENT).total == 2
    assert store.list_verifications(application_id="demo-web").items[0].id == third.id
    assert store.list_verifications(verdict="resolved").items[0].id == second.id
    assert store.list_verifications(execution_id=first.execution_id).total == 1
    paged = store.list_verifications(limit=1, offset=1)
    assert paged.total == 3 and paged.count == 1 and paged.items[0].id == second.id


def test_a_bad_page_is_refused(stores: tuple[SqlVerificationStore, SqlAuditStore]) -> None:
    store, _ = stores
    with pytest.raises(ValueError):
        store.list_verifications(limit=0)
    with pytest.raises(ValueError):
        store.list_verifications(limit=101)
    with pytest.raises(ValueError):
        store.list_verifications(offset=-1)


def test_a_bad_database_url_is_refused() -> None:
    with pytest.raises(ValueError):
        SqlVerificationStore("mysql://localhost/db")