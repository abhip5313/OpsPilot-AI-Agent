"""Unit tests for the audit log in the database (real SQLite file)."""

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.audit.handler import install_audit_handler, remove_audit_handler
from app.audit.store import SqlAuditStore
from app.core.audit import audit_event

INCIDENT_A = "11111111-1111-4111-8111-111111111111"
INCIDENT_B = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlAuditStore]:
    opened = SqlAuditStore(f"sqlite:///{(tmp_path / 'audit.db').as_posix()}")
    yield opened
    opened.close()


def test_records_are_kept_newest_first_with_filters_and_pages(store: SqlAuditStore) -> None:
    store.record("tool_call", {"tool": "a"}, incident_id=INCIDENT_A, application_id="shop-api", actor="alice")
    store.record("note_added", {"note_id": "n1"})
    store.record("tool_call", {"tool": "b"}, incident_id=INCIDENT_B, application_id="demo-api")

    page = store.list_events()
    assert (page.total, page.count) == (3, 3)
    assert [item.details for item in page.items] == [{"tool": "b"}, {"note_id": "n1"}, {"tool": "a"}]
    assert page.items[2].actor == "alice" and page.items[2].created_at.tzinfo is not None
    assert store.list_events(event="tool_call").total == 2
    assert store.list_events(incident_id=INCIDENT_A).total == 1
    assert store.list_events(application_id="demo-api").items[0].details == {"tool": "b"}
    paged = store.list_events(limit=1, offset=1)
    assert paged.total == 3 and paged.count == 1 and paged.items[0].event == "note_added"


def test_bad_page_values_are_refused(store: SqlAuditStore) -> None:
    for limit, offset in ((0, 0), (201, 0), (10, -1)):
        with pytest.raises(ValueError):
            store.list_events(limit=limit, offset=offset)


def test_secrets_are_redacted_and_large_records_are_cut(store: SqlAuditStore) -> None:
    store.record("tool_call", {"args": {"note": "login failed password=hunter2abc"}, "list": ["token: abcd1234efgh"]})
    store.record("tool_call", {"output": "x" * 10_000, "tool": "big"})
    big, small = store.list_events().items
    assert big.details["truncated"] is True and "output" in big.details["keys"]
    assert "hunter2abc" not in str(small.details) and "abcd1234efgh" not in str(small.details)


def test_an_id_that_is_not_an_incident_id_is_not_kept_in_the_incident_column(store: SqlAuditStore) -> None:
    store.record("tool_call", {}, incident_id="not-an-id")
    assert store.list_events().items[0].incident_id is None


@pytest.fixture
def handler_store(store: SqlAuditStore) -> Iterator[SqlAuditStore]:
    handler = install_audit_handler(store)
    yield store
    remove_audit_handler(handler)


def test_audit_events_are_copied_to_the_database(handler_store: SqlAuditStore) -> None:
    audit_event("chat_request", thread_id="t-1", incident_id=INCIDENT_A, application_id="shop-api")
    entry = handler_store.list_events().items[0]
    assert entry.event == "chat_request" and entry.incident_id == INCIDENT_A and entry.application_id == "shop-api"
    assert entry.details == {"thread_id": "t-1", "incident_id": INCIDENT_A, "application_id": "shop-api"}


def test_approval_events_are_not_copied_twice(handler_store: SqlAuditStore) -> None:
    audit_event("approval_requested", approval_id="x")
    assert handler_store.list_events().total == 0


def test_the_handler_can_be_removed(store: SqlAuditStore) -> None:
    audit_logger = logging.getLogger("opspilot.audit")
    level = audit_logger.level
    handler = install_audit_handler(store)
    remove_audit_handler(handler)
    audit_event("chat_request", thread_id="t-2")
    assert store.list_events().total == 0
    assert audit_logger.level == level and handler not in audit_logger.handlers


def test_a_broken_database_never_breaks_the_audit_call() -> None:
    class Broken:
        def record(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("database down")

    handler = install_audit_handler(Broken())  # type: ignore[arg-type]
    try:
        audit_event("chat_request", thread_id="t-3")
        audit_event("chat_request", thread_id="t-4")
        assert handler.failures == 2
    finally:
        remove_audit_handler(handler)