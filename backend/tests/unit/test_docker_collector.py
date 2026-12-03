"""Unit tests for the Docker event collector (no Docker or Redis needed)."""

from collections.abc import Iterator
from typing import Any

from redis import RedisError

from app.collectors.docker_collector import DockerEventCollector
from app.events.models import OpsEvent
from app.events.sink import InMemoryEventSink


def make_raw(action: str, *, exit_code: str | None = None, time: int = 100) -> dict[str, Any]:
    attributes: dict[str, Any] = {"name": "demo-crash", "image": "alpine", "opspilot.application": "demo-api"}
    if exit_code is not None:
        attributes["exitCode"] = exit_code
    return {
        "Type": "container",
        "Action": action,
        "Actor": {"ID": "abcdef1234567890" * 4, "Attributes": attributes},
        "time": time,
        "timeNano": time * 1_000_000_000,
    }


DIED = make_raw("die", exit_code="3", time=100)
STARTED = make_raw("start", time=101)


def no_stream(since: int | None) -> Iterator[dict[str, Any] | None]:
    return iter(())


def test_relevant_event_is_published() -> None:
    sink = InMemoryEventSink()
    collector = DockerEventCollector(no_stream, sink)
    assert collector.handle(DIED) is True
    assert [e.event_type for e in sink.recent()] == ["docker.container_died"]


def test_irrelevant_event_is_ignored() -> None:
    sink = InMemoryEventSink()
    collector = DockerEventCollector(no_stream, sink)
    assert collector.handle(make_raw("kill")) is False
    assert sink.recent() == []


def test_duplicate_event_is_stored_once() -> None:
    sink = InMemoryEventSink()
    collector = DockerEventCollector(no_stream, sink)
    assert collector.handle(DIED) is True
    assert collector.handle(DIED) is False
    assert len(sink.recent()) == 1


def test_cursor_follows_event_time_even_for_ignored_events() -> None:
    collector = DockerEventCollector(no_stream, InMemoryEventSink())
    assert collector.cursor is None
    collector.handle(make_raw("die", exit_code="1", time=100))
    collector.handle(make_raw("kill", time=105))
    assert collector.cursor == 105


def test_consume_stops_when_asked() -> None:
    sink = InMemoryEventSink()
    collector = DockerEventCollector(no_stream, sink)
    collector.consume(iter([DIED, None, STARTED]), should_stop=lambda: len(sink.recent()) >= 1)
    assert len(sink.recent()) == 1


def test_reconnects_after_stream_failure_and_resumes_from_cursor() -> None:
    sink = InMemoryEventSink()
    calls: list[int | None] = []
    stop = {"value": False}

    def stream(since: int | None) -> Iterator[dict[str, Any] | None]:
        calls.append(since)
        if len(calls) == 1:
            yield DIED
            raise OSError("stream broke")
        yield STARTED
        stop["value"] = True

    collector = DockerEventCollector(stream, sink, retry_seconds=0, sleep=lambda seconds: None)
    collector.run_forever(should_stop=lambda: stop["value"])

    assert calls == [None, 100]
    assert len(sink.recent()) == 2


def test_sink_failure_does_not_lose_the_event() -> None:
    class FlakySink:
        def __init__(self) -> None:
            self.fail = True
            self.inner = InMemoryEventSink()

        def publish(self, event: OpsEvent) -> bool:
            if self.fail:
                self.fail = False
                raise RedisError("down")
            return self.inner.publish(event)

        def recent(self, limit: int = 50) -> list[OpsEvent]:
            return self.inner.recent(limit)

    sink = FlakySink()
    calls: list[int | None] = []
    stop = {"value": False}

    def stream(since: int | None) -> Iterator[dict[str, Any] | None]:
        calls.append(since)
        yield DIED
        if len(calls) >= 2:
            stop["value"] = True

    collector = DockerEventCollector(stream, sink, retry_seconds=0, sleep=lambda seconds: None)
    collector.run_forever(should_stop=lambda: stop["value"])

    assert calls == [None, 100]  # second attempt re-reads from the failed event's second
    assert [e.event_type for e in sink.recent()] == ["docker.container_died"]