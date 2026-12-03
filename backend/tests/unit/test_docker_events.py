"""Unit tests for converting Docker events into OpsEvents."""

from typing import Any

import pytest

from app.events.docker_events import docker_event_to_ops_event as convert
from app.events.models import EventSource


def make_raw(
    action: str,
    *,
    exit_code: str | None = None,
    labels: dict[str, str] | None = None,
    name: str = "demo-api-test",
    time: int = 1_700_000_000,
    nano: int = 1_700_000_000_123_456_789,
) -> dict[str, Any]:
    attributes: dict[str, Any] = {"name": name, "image": "alpine"}
    if exit_code is not None:
        attributes["exitCode"] = exit_code
    # labels=None means "a normal OpsPilot container"; labels={} means "no labels at all".
    attributes.update({"opspilot.application": "demo-api"} if labels is None else labels)
    return {
        "Type": "container",
        "Action": action,
        "Actor": {"ID": "abcdef1234567890" * 4, "Attributes": attributes},
        "time": time,
        "timeNano": nano,
    }


def test_die_with_nonzero_exit_is_error() -> None:
    event = convert(make_raw("die", exit_code="3", name="demo-crash"))
    assert event is not None
    assert event.event_type == "docker.container_died"
    assert event.severity_hint == "error"
    assert event.source == EventSource.DOCKER
    assert event.application_id == "demo-api"
    assert event.environment == "staging"
    assert event.data["exit_code"] == 3
    assert event.data["container"] == "demo-crash"
    assert event.data["container_id"] == "abcdef123456"


def test_die_with_zero_exit_is_info() -> None:
    event = convert(make_raw("die", exit_code="0"))
    assert event is not None
    assert event.severity_hint == "info"


def test_oom_is_error() -> None:
    event = convert(make_raw("oom"))
    assert event is not None
    assert event.event_type == "docker.container_oom"
    assert event.severity_hint == "error"


def test_unhealthy_is_error() -> None:
    event = convert(make_raw("health_status: unhealthy"))
    assert event is not None
    assert event.event_type == "docker.container_unhealthy"
    assert event.severity_hint == "error"


def test_healthy_is_info() -> None:
    event = convert(make_raw("health_status: healthy"))
    assert event is not None
    assert event.event_type == "docker.container_healthy"
    assert event.severity_hint == "info"


@pytest.mark.parametrize(
    ("action", "event_type", "severity"),
    [
        ("start", "docker.container_started", "info"),
        ("restart", "docker.container_restarted", "warning"),
    ],
)
def test_start_and_restart(action: str, event_type: str, severity: str) -> None:
    event = convert(make_raw(action))
    assert event is not None
    assert event.event_type == event_type
    assert event.severity_hint == severity


def test_health_starting_is_ignored() -> None:
    assert convert(make_raw("health_status: starting")) is None


def test_container_without_label_is_ignored() -> None:
    assert convert(make_raw("die", exit_code="1", labels={})) is None


def test_unknown_application_is_ignored() -> None:
    assert convert(make_raw("die", exit_code="1", labels={"opspilot.application": "not-registered"})) is None


def test_invalid_application_label_is_ignored() -> None:
    assert convert(make_raw("die", exit_code="1", labels={"opspilot.application": "Bad_ID"})) is None


def test_irrelevant_actions_are_ignored() -> None:
    for action in ("kill", "stop", "attach", "exec_create: sh"):
        assert convert(make_raw(action)) is None


def test_dedup_key_is_stable_and_unique() -> None:
    first = convert(make_raw("die", exit_code="3"))
    again = convert(make_raw("die", exit_code="3"))
    other = convert(make_raw("start"))
    assert first is not None and again is not None and other is not None
    assert first.dedup_key == again.dedup_key
    assert first.dedup_key != other.dedup_key


def test_long_container_name_is_clipped() -> None:
    event = convert(make_raw("start", name="x" * 500))
    assert event is not None
    assert len(event.data["container"]) == 100


def test_malformed_events_are_ignored() -> None:
    assert convert({}) is None
    assert convert({"Type": "container", "Action": "die"}) is None
    assert convert({**make_raw("die", exit_code="1"), "Type": "network"}) is None