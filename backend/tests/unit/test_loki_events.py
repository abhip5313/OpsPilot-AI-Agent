"""Unit tests for the Kubernetes events LogQL builder, parser and search (fake Loki)."""

import pytest

from app.core.exceptions import LokiUnavailableError
from app.integrations.loki_events import build_events_logql, parse_event, search_events
from app.integrations.loki_logs import MAX_LIMIT, MAX_SINCE_SECONDS
from app.integrations.loki_models import LogEntry
from tests.loki_fakes import FakeLoki

SELECTOR = '{job="integrations/kubernetes/eventhandler",namespace="demo"}'

BACKOFF = (
    "name=demo-api-68b5686b56-9bwxh kind=Pod objectAPIversion=v1 objectRV=902 eventRV=7375 "
    "reportinginstance=local-control-plane reportingcontroller=kubelet sourcecomponent=kubelet "
    "sourcehost=local-control-plane reason=BackOff type=Warning count=57 "
    'msg="Back-off restarting failed container api in pod demo-api-68b5686b56-9bwxh_demo(6418ed93)" '
)
PULLING = (
    "name=demo-api-68b5686b56-9bwxh kind=Pod reason=Pulling type=Normal count=19 "
    r'msg="Pulling image \"polinux/stress\"" '
)


def raw(line: str) -> LogEntry:
    return LogEntry(timestamp="2026-12-03T05:54:26+00:00", namespace="demo", line=line)


def test_namespace_only() -> None:
    assert build_events_logql("demo") == SELECTOR


def test_all_parts_in_fixed_order() -> None:
    query = build_events_logql("demo", application="demo-api", pod="demo-api-1", contains="Back-off", warnings_only=True)
    assert query == SELECTOR + ' |= "demo-api" |= "demo-api-1" |= "type=Warning" |= "Back-off"'


def test_text_filter_is_escaped() -> None:
    assert build_events_logql("demo", contains='a"b') == SELECTOR + r' |= "a\"b"'


@pytest.mark.parametrize(
    "kwargs",
    [
        {"namespace": 'demo"}'},
        {"namespace": "Demo"},
        {"namespace": "demo", "application": '"} or {x="'},
        {"namespace": "demo", "application": "a b"},
        {"namespace": "demo", "pod": "x{"},
        {"namespace": "demo", "contains": ""},
        {"namespace": "demo", "contains": "a\tb"},
        {"namespace": "demo", "contains": "x" * 101},
    ],
)
def test_invalid_parts_are_rejected(kwargs: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        build_events_logql(**kwargs)


def test_parse_warning_event() -> None:
    event = parse_event(raw(BACKOFF))
    assert event.object_name == "demo-api-68b5686b56-9bwxh"
    assert event.kind == "Pod"
    assert event.reason == "BackOff"
    assert event.event_type == "Warning"
    assert event.count == 57
    assert event.message.startswith("Back-off restarting failed container api")
    assert event.namespace == "demo"


def test_parse_unescapes_quotes_in_message() -> None:
    event = parse_event(raw(PULLING))
    assert event.reason == "Pulling"
    assert event.message == 'Pulling image "polinux/stress"'


def test_unparseable_line_keeps_the_raw_text() -> None:
    event = parse_event(raw("something completely different"))
    assert event.reason is None
    assert event.count is None
    assert event.message == "something completely different"


def test_message_is_redacted_and_cut() -> None:
    secret = parse_event(raw('name=x reason=Failed type=Warning count=1 msg="login token=abc12345xyz failed"'))
    assert "abc12345xyz" not in secret.message
    long = parse_event(raw('name=x reason=Failed type=Warning count=1 msg="' + "a" * 500 + '"'))
    assert len(long.message) == 300


def test_search_parses_counts_warnings_and_calls_loki_once() -> None:
    reader = FakeLoki(entries=[raw(PULLING), raw(BACKOFF)])
    result = search_events(reader, "demo", application="demo-api", warnings_only=True, since_seconds=7200, limit=30)
    assert reader.calls == [
        {"logql": SELECTOR + ' |= "demo-api" |= "type=Warning"', "limit": 30, "since_seconds": 7200}
    ]
    assert result.count == 2
    assert result.warning_count == 1
    assert [e.reason for e in result.entries] == ["Pulling", "BackOff"]


def test_search_without_events_is_empty() -> None:
    result = search_events(FakeLoki(), "demo")
    assert (result.count, result.warning_count, result.entries) == (0, 0, [])


@pytest.mark.parametrize("limit", [0, MAX_LIMIT + 1])
def test_limit_out_of_range(limit: int) -> None:
    reader = FakeLoki()
    with pytest.raises(ValueError):
        search_events(reader, "demo", limit=limit)
    assert reader.calls == []


@pytest.mark.parametrize("since_seconds", [59, MAX_SINCE_SECONDS + 1])
def test_time_range_out_of_range(since_seconds: int) -> None:
    reader = FakeLoki()
    with pytest.raises(ValueError):
        search_events(reader, "demo", since_seconds=since_seconds)
    assert reader.calls == []


def test_unreachable_loki_propagates() -> None:
    with pytest.raises(LokiUnavailableError):
        search_events(FakeLoki(error=LokiUnavailableError("down")), "demo")