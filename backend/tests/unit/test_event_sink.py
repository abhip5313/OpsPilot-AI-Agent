"""Unit tests for the in-memory event sink."""

from app.events.models import EventSource, OpsEvent
from app.events.sink import InMemoryEventSink


def make_event(key: str) -> OpsEvent:
    return OpsEvent(
        source=EventSource.GITHUB,
        event_type="github.push",
        application_id="demo-api",
        environment="staging",
        dedup_key=key,
    )


def test_duplicate_is_rejected() -> None:
    sink = InMemoryEventSink()
    assert sink.publish(make_event("k1")) is True
    assert sink.publish(make_event("k1")) is False
    assert len(sink.recent()) == 1


def test_recent_returns_newest_first() -> None:
    sink = InMemoryEventSink()
    sink.publish(make_event("k1"))
    sink.publish(make_event("k2"))
    assert [e.dedup_key for e in sink.recent()] == ["k2", "k1"]


def test_store_is_bounded() -> None:
    sink = InMemoryEventSink(max_events=2)
    for key in ("k1", "k2", "k3"):
        sink.publish(make_event(key))
    assert [e.dedup_key for e in sink.recent()] == ["k3", "k2"]
