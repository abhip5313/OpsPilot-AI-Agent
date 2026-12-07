"""Tests for raising alerts: the rules, the channels and the webhook (fake HTTP, real SQLite files)."""

import json
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.alerts.models import Alert
from app.alerts.notifiers import AlertDeliveryError, LogNotifier, WebhookNotifier, alert_text
from app.alerts.service import AlertService
from app.alerts.store import SqlAlertStore
from app.incidents.store import SqlIncidentStore
from tests.unit.test_incident_correlation import make_trigger, oom


class Recorder:
    def __init__(self, name: str = "recorder", fail: bool = False) -> None:
        self.name = name
        self.fail = fail
        self.sent: list[Alert] = []

    def send(self, alert: Alert) -> None:
        if self.fail:
            raise AlertDeliveryError("boom")
        self.sent.append(alert)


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


def test_a_new_incident_raises_an_alert_and_it_is_sent(incidents: SqlIncidentStore, alerts: SqlAlertStore) -> None:
    recorder = Recorder()
    service = AlertService(alerts, [recorder], "high")
    recorded = incidents.record_event(make_trigger(), 900)
    alert = service.notify(recorded)
    assert alert is not None
    assert (alert.kind, alert.severity, alert.status, alert.incident_id) == ("incident_opened", "high", "new", recorded.incident.id)
    assert alert.delivery == {"recorder": "sent"} and recorder.sent == [alert.model_copy(update={"delivery": {}})]
    kept = alerts.get(alert.id)
    assert kept is not None and kept.delivery == {"recorder": "sent"}
    assert recorded.incident.id in alert.message and "shop-api" in alert.message


def test_a_problem_below_the_minimum_raises_nothing(incidents: SqlIncidentStore, alerts: SqlAlertStore) -> None:
    recorder = Recorder()
    service = AlertService(alerts, [recorder], "high")
    assert service.notify(incidents.record_event(make_trigger(severity="medium"), 900)) is None
    assert recorder.sent == [] and alerts.list_alerts().total == 0


def test_an_event_that_is_processed_again_does_not_alert_again(incidents: SqlIncidentStore, alerts: SqlAlertStore) -> None:
    recorder = Recorder()
    service = AlertService(alerts, [recorder], "high")
    recorded = incidents.record_event(make_trigger(), 900)
    assert service.notify(recorded) is not None
    assert service.notify(recorded) is None  # the same alert is never kept twice
    again = incidents.record_event(make_trigger(), 900)  # the same event id: a retry
    assert again.duplicate and service.notify(again) is None
    assert len(recorder.sent) == 1


def test_another_event_of_the_same_incident_raises_nothing(incidents: SqlIncidentStore, alerts: SqlAlertStore) -> None:
    service = AlertService(alerts, [Recorder()], "high")
    service.notify(incidents.record_event(make_trigger(event_id="e-1"), 900))
    same = incidents.record_event(make_trigger(event_id="e-2"), 900)
    assert not same.created and not same.severity_raised
    assert service.notify(same) is None


def test_a_higher_severity_raises_an_alert(incidents: SqlIncidentStore, alerts: SqlAlertStore) -> None:
    recorder = Recorder()
    service = AlertService(alerts, [recorder], "high")
    first = incidents.record_event(make_trigger(severity="medium"), 900)
    assert service.notify(first) is None  # below the minimum
    raised = incidents.record_event(oom("e-2"), 900)  # critical
    assert raised.severity_raised and raised.previous_severity == "medium"
    alert = service.notify(raised)
    assert alert is not None and (alert.kind, alert.severity) == ("severity_raised", "critical")
    assert "medium" in alert.message and "critical" in alert.message


def test_a_raise_that_stays_below_the_minimum_raises_nothing(incidents: SqlIncidentStore, alerts: SqlAlertStore) -> None:
    service = AlertService(alerts, [Recorder()], "critical")
    service.notify(incidents.record_event(make_trigger(severity="medium"), 900))
    raised = incidents.record_event(make_trigger(event_id="e-2", severity="high", signature_id="pod_failed"), 900)
    assert raised.severity_raised and service.notify(raised) is None


def test_a_broken_channel_does_not_stop_the_others(incidents: SqlIncidentStore, alerts: SqlAlertStore) -> None:
    good = Recorder("good")
    service = AlertService(alerts, [Recorder("bad", fail=True), good], "high")
    alert = service.notify(incidents.record_event(make_trigger(), 900))
    assert alert is not None and alert.delivery == {"bad": "failed", "good": "sent"}
    assert len(good.sent) == 1
    kept = alerts.get(alert.id)
    assert kept is not None and kept.delivery == {"bad": "failed", "good": "sent"}


def test_the_log_channel_writes_an_audit_record(caplog: pytest.LogCaptureFixture) -> None:
    alert = make_alert()
    with caplog.at_level("INFO"):
        LogNotifier().send(alert)
    assert any("alert_raised" in record.getMessage() for record in caplog.records)
    assert any("ALERT" in record.getMessage() for record in caplog.records)


# ---- the webhook ----


def make_alert(**overrides: object) -> Alert:
    fields: dict[str, object] = {
        "id": "33333333-3333-4333-8333-333333333333",
        "created_at": datetime.now(timezone.utc),
        "incident_id": "11111111-1111-4111-8111-111111111111",
        "application_id": "shop-api",
        "environment": "production",
        "severity": "critical",
        "kind": "incident_opened",
        "title": "Container crash loop in shop-api",
        "message": "A new critical incident was opened",
        "status": "new",
    }
    fields.update(overrides)
    return Alert(**fields)  # type: ignore[arg-type]


URL = "https://hooks.example.test/services/secret-token-123"


def webhook(handler: object, payload_format: str = "generic") -> WebhookNotifier:
    return WebhookNotifier(URL, payload_format, 2.0, transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


def test_the_webhook_formats() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    webhook(handler, "slack").send(make_alert())
    webhook(handler, "discord").send(make_alert())
    webhook(handler, "generic").send(make_alert())
    slack, discord, generic = (json.loads(request.content) for request in seen)
    assert list(slack) == ["text"] and slack["text"].startswith("[CRITICAL] Container crash loop in shop-api")
    assert list(discord) == ["content"] and "production" in discord["content"]
    assert generic["alert"]["severity"] == "critical" and generic["alert"]["application_id"] == "shop-api"
    assert all(str(request.url) == URL for request in seen)


def test_the_webhook_text_is_redacted() -> None:
    assert "hunter2abc" not in alert_text(make_alert(message="login failed password=hunter2abc"))


def test_a_webhook_that_fails_raises_an_error_without_the_url() -> None:
    def server_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    for handler in (server_error, unreachable):
        with pytest.raises(AlertDeliveryError) as caught:
            webhook(handler).send(make_alert())
        assert "secret-token-123" not in str(caught.value) and "hooks.example.test" not in str(caught.value)


def test_a_redirect_is_not_followed() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})

    with pytest.raises(AlertDeliveryError):
        webhook(handler).send(make_alert())
    assert len(seen) == 1


def test_a_webhook_url_must_be_http_or_https() -> None:
    for url in ("ftp://example.test/x", "file:///etc/passwd", "hooks.example.test"):
        with pytest.raises(ValueError):
            WebhookNotifier(url)