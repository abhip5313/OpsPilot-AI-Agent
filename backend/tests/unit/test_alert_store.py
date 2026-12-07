"""Unit tests for keeping alerts (real SQLite file)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.alerts.models import NewAlert
from app.alerts.store import SqlAlertStore

INCIDENT_A = "11111111-1111-4111-8111-111111111111"
INCIDENT_B = "22222222-2222-4222-8222-222222222222"
MISSING = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlAlertStore]:
    opened = SqlAlertStore(f"sqlite:///{(tmp_path / 'alerts.db').as_posix()}")
    yield opened
    opened.close()


def new_alert(**overrides: Any) -> NewAlert:
    fields: dict[str, Any] = {
        "incident_id": INCIDENT_A,
        "application_id": "shop-api",
        "environment": "production",
        "severity": "critical",
        "kind": "incident_opened",
        "title": "Container crash loop in shop-api",
        "message": "A new critical incident was opened",
    }
    fields.update(overrides)
    return NewAlert(**fields)


def test_an_alert_is_kept_and_read_back(store: SqlAlertStore) -> None:
    saved = store.save(new_alert())
    assert saved is not None
    assert (saved.status, saved.severity, saved.kind, saved.delivery) == ("new", "critical", "incident_opened", {})
    assert saved.acknowledged_at is None and saved.created_at.tzinfo is not None
    assert store.get(saved.id) == saved
    assert store.get(MISSING) is None


def test_the_same_alert_is_never_kept_twice(store: SqlAlertStore) -> None:
    assert store.save(new_alert()) is not None
    assert store.save(new_alert()) is None
    assert store.save(new_alert(severity="high")) is not None  # another severity is another alert
    assert store.save(new_alert(kind="severity_raised")) is not None
    assert store.save(new_alert(incident_id=INCIDENT_B)) is not None
    assert store.list_alerts().total == 4


def test_alerts_are_listed_newest_first_with_filters_and_pages(store: SqlAlertStore) -> None:
    first = store.save(new_alert(severity="high"))
    second = store.save(new_alert(severity="critical", kind="severity_raised"))
    third = store.save(new_alert(incident_id=INCIDENT_B, severity="critical"))
    assert first is not None and second is not None and third is not None
    store.acknowledge(first.id)

    assert [item.id for item in store.list_alerts().items] == [third.id, second.id, first.id]
    assert [item.id for item in store.list_alerts(severity="critical").items] == [third.id, second.id]
    assert [item.id for item in store.list_alerts(status="acknowledged").items] == [first.id]
    assert [item.id for item in store.list_alerts(status="new", incident_id=INCIDENT_A).items] == [second.id]
    page = store.list_alerts(limit=2, offset=1)
    assert (page.total, page.count, [item.id for item in page.items]) == (3, 2, [second.id, first.id])


def test_bad_page_values_are_refused(store: SqlAlertStore) -> None:
    for limit, offset in ((0, 0), (101, 0), (10, -1)):
        with pytest.raises(ValueError):
            store.list_alerts(limit=limit, offset=offset)


def test_acknowledging_marks_the_alert_once(store: SqlAlertStore) -> None:
    saved = store.save(new_alert())
    assert saved is not None
    first = store.acknowledge(saved.id)
    assert first is not None and first.status == "acknowledged" and first.acknowledged_at is not None
    again = store.acknowledge(saved.id)
    assert again is not None and again.acknowledged_at == first.acknowledged_at
    assert store.acknowledge(MISSING) is None


def test_the_delivery_is_kept(store: SqlAlertStore) -> None:
    saved = store.save(new_alert())
    assert saved is not None
    store.set_delivery(saved.id, {"log": "sent", "webhook": "failed"})
    read = store.get(saved.id)
    assert read is not None and read.delivery == {"log": "sent", "webhook": "failed"}
    store.set_delivery(MISSING, {"log": "sent"})  # an unknown alert is ignored


def test_secrets_are_redacted_before_they_are_kept(store: SqlAlertStore) -> None:
    saved = store.save(new_alert(message="db login failed password=hunter2abc", title="token: abcd1234efgh leaked"))
    assert saved is not None
    assert "hunter2abc" not in saved.message and "abcd1234efgh" not in saved.title
    assert "[REDACTED]" in saved.message