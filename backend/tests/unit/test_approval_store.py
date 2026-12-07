"""Unit tests for the approvals: states, expiry, single use and the audit records (real SQLite file)."""

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.approvals.models import NewApproval
from app.approvals.store import SqlApprovalStore
from app.audit.store import SqlAuditStore

INCIDENT_A = "11111111-1111-4111-8111-111111111111"
INCIDENT_B = "22222222-2222-4222-8222-222222222222"
MISSING = "00000000-0000-0000-0000-000000000000"


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite:///{(tmp_path / 'approvals.db').as_posix()}"


@pytest.fixture
def store(db_url: str, clock: FakeClock) -> Iterator[SqlApprovalStore]:
    opened = SqlApprovalStore(db_url, ttl_seconds=3600, valid_seconds=1800, clock=clock)
    yield opened
    opened.close()


@pytest.fixture
def audit(db_url: str) -> Iterator[SqlAuditStore]:
    opened = SqlAuditStore(db_url)
    yield opened
    opened.close()


def new_approval(**overrides: Any) -> NewApproval:
    fields: dict[str, Any] = {
        "incident_id": INCIDENT_A,
        "application_id": "shop-api",
        "environment": "production",
        "cluster_id": "kind-local",
        "namespace": "shop",
        "action_type": "rollout_restart",
        "deployment": "shop-api",
        "reason": "The pods are stuck after a bad config",
        "requested_by": "carol",
    }
    fields.update(overrides)
    return NewApproval(**fields)


def test_a_request_is_kept_pending_with_an_expiry_and_an_audit_record(
    store: SqlApprovalStore, audit: SqlAuditStore, clock: FakeClock
) -> None:
    outcome = store.create(new_approval())
    assert outcome.kind == "created"
    approval = outcome.approval
    assert (approval.status, approval.requested_by, approval.deployment) == ("pending", "carol", "shop-api")
    assert approval.expires_at == clock.now + timedelta(hours=1)
    assert approval.decided_by is None and approval.used_at is None and approval.valid_until is None
    assert store.get(approval.id) == approval
    entries = audit.list_events(event="approval_requested").items
    assert len(entries) == 1
    assert entries[0].actor == "carol" and entries[0].incident_id == INCIDENT_A
    assert entries[0].details["deployment"] == "shop-api" and entries[0].details["approval_id"] == approval.id


def test_the_same_request_is_not_kept_twice_while_it_waits(
    store: SqlApprovalStore, audit: SqlAuditStore, clock: FakeClock
) -> None:
    first = store.create(new_approval())
    again = store.create(new_approval())
    assert again.kind == "duplicate" and again.approval.id == first.approval.id
    assert audit.list_events(event="approval_requested").total == 1
    assert store.create(new_approval(deployment="shop-web")).kind == "created"  # another Deployment
    assert store.create(new_approval(incident_id=INCIDENT_B)).kind == "created"  # another incident
    clock.advance(3601)  # the first one expired: it may be asked again
    renewed = store.create(new_approval())
    assert renewed.kind == "created" and renewed.approval.id != first.approval.id


def test_a_request_is_approved(store: SqlApprovalStore, audit: SqlAuditStore, clock: FakeClock) -> None:
    approval = store.create(new_approval()).approval
    clock.advance(60)
    outcome = store.decide(approval.id, True, "alice", "Looks right. token: abcd1234efgh")
    assert outcome.kind == "decided" and outcome.approval is not None
    decided = outcome.approval
    assert (decided.status, decided.decided_by, decided.decided_at) == ("approved", "alice", clock.now)
    assert decided.valid_until == clock.now + timedelta(minutes=30)
    assert decided.decision_comment is not None and "abcd1234efgh" not in decided.decision_comment
    entry = audit.list_events(event="approval_approved").items[0]
    assert entry.actor == "alice" and entry.details["approval_id"] == approval.id
    assert "abcd1234efgh" not in str(entry.details)


def test_a_request_is_rejected(store: SqlApprovalStore, audit: SqlAuditStore) -> None:
    approval = store.create(new_approval()).approval
    outcome = store.decide(approval.id, False, "bob", "Not the right Deployment")
    assert outcome.kind == "decided" and outcome.approval is not None
    assert (outcome.approval.status, outcome.approval.valid_until) == ("rejected", None)
    assert audit.list_events(event="approval_rejected").items[0].actor == "bob"


def test_a_decided_request_cannot_be_decided_again(store: SqlApprovalStore, audit: SqlAuditStore) -> None:
    approval = store.create(new_approval()).approval
    store.decide(approval.id, True, "alice", None)
    second = store.decide(approval.id, False, "bob", "Changed my mind")
    assert second.kind == "not_pending" and second.approval is not None and second.approval.status == "approved"
    assert second.approval.decided_by == "alice"
    refused = audit.list_events(event="approval_decision_refused").items[0]
    assert refused.details["current_status"] == "approved" and refused.details["attempted"] == "reject"
    assert refused.actor == "bob"


def test_an_expired_request_cannot_be_decided(store: SqlApprovalStore, audit: SqlAuditStore, clock: FakeClock) -> None:
    approval = store.create(new_approval()).approval
    clock.advance(3601)
    outcome = store.decide(approval.id, True, "alice", None)
    assert outcome.kind == "expired" and outcome.approval is not None and outcome.approval.status == "expired"
    read = store.get(approval.id)
    assert read is not None and read.status == "expired" and read.decided_by is None
    assert audit.list_events(event="approval_decision_refused").items[0].details["current_status"] == "expired"


def test_an_unknown_request_is_refused_and_audited(store: SqlApprovalStore, audit: SqlAuditStore) -> None:
    outcome = store.decide(MISSING, True, "alice", None)
    assert outcome.kind == "not_found" and outcome.approval is None
    assert audit.list_events(event="approval_decision_refused").items[0].details["current_status"] == "not_found"
    assert store.get(MISSING) is None


def test_an_approval_that_is_not_used_in_time_expires(store: SqlApprovalStore, clock: FakeClock) -> None:
    approval = store.create(new_approval()).approval
    store.decide(approval.id, True, "alice", None)
    clock.advance(1801)
    read = store.get(approval.id)
    assert read is not None and read.status == "expired"
    assert store.mark_used(approval.id) is False


def test_an_approval_can_be_used_once(store: SqlApprovalStore, audit: SqlAuditStore, clock: FakeClock) -> None:
    approval = store.create(new_approval()).approval
    assert store.mark_used(approval.id) is False  # still pending
    store.decide(approval.id, True, "alice", None)
    clock.advance(10)
    assert store.mark_used(approval.id) is True
    read = store.get(approval.id)
    assert read is not None and read.status == "used" and read.used_at == clock.now
    assert store.mark_used(approval.id) is False
    assert store.mark_used(MISSING) is False
    assert audit.list_events(event="approval_used").total == 1
    assert audit.list_events(event="approval_use_refused").total == 3


def test_a_rejected_request_cannot_be_used(store: SqlApprovalStore) -> None:
    approval = store.create(new_approval()).approval
    store.decide(approval.id, False, "bob", "No")
    assert store.mark_used(approval.id) is False


def test_the_list_filters_by_status_incident_and_page(store: SqlApprovalStore, clock: FakeClock) -> None:
    first = store.create(new_approval(deployment="web-a")).approval
    second = store.create(new_approval(deployment="web-b")).approval
    third = store.create(new_approval(deployment="web-c")).approval
    other = store.create(new_approval(incident_id=INCIDENT_B, deployment="web-d")).approval
    store.decide(first.id, True, "alice", None)
    store.decide(second.id, False, "bob", "No")

    def ids(**filters: Any) -> list[str]:
        return [item.id for item in store.list_approvals(**filters).items]

    assert ids(status="approved") == [first.id]
    assert ids(status="rejected") == [second.id]
    assert ids(status="pending") == [other.id, third.id]
    assert ids(incident_id=INCIDENT_B) == [other.id]
    assert ids(application_id="shop-api") == [other.id, third.id, second.id, first.id]
    assert store.list_approvals().total == 4
    page = store.list_approvals(limit=2, offset=1)
    assert (page.total, page.count, [item.id for item in page.items]) == (4, 2, [third.id, second.id])

    store.mark_used(first.id)
    assert ids(status="used") == [first.id] and ids(status="approved") == []
    clock.advance(3601)
    assert ids(status="expired") == [other.id, third.id]
    assert ids(status="pending") == []
    assert ids(status="used") == [first.id] and ids(status="rejected") == [second.id]


def test_bad_page_values_are_refused(store: SqlApprovalStore) -> None:
    for limit, offset in ((0, 0), (101, 0), (10, -1)):
        with pytest.raises(ValueError):
            store.list_approvals(limit=limit, offset=offset)


def test_a_reason_with_a_secret_is_redacted(store: SqlApprovalStore) -> None:
    approval = store.create(new_approval(reason="restart it, login failed password=hunter2abc")).approval
    assert "hunter2abc" not in approval.reason