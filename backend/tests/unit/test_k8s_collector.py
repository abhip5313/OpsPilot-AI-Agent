"""Unit tests for the Kubernetes pod collector (no cluster or Redis needed)."""

from collections.abc import Iterator
from datetime import datetime, timezone
from types import SimpleNamespace as ns
from typing import Any

from redis import RedisError

from app.collectors.k8s_collector import KubernetesPodCollector
from app.events.models import OpsEvent
from app.events.sink import InMemoryEventSink

T = datetime(2026, 12, 3, 4, 2, 27, tzinfo=timezone.utc)


def make_pod(*, crashing: bool, uid: str = "uid-1") -> Any:
    if crashing:
        state = ns(running=None, waiting=ns(reason="CrashLoopBackOff", message="back-off"), terminated=None)
        last_state = ns(terminated=ns(reason="OOMKilled", exit_code=137, finished_at=T))
        status = ns(name="api", ready=False, restart_count=4, state=state, last_state=last_state)
    else:
        state = ns(running=ns(started_at=T), waiting=None, terminated=None)
        status = ns(name="api", ready=True, restart_count=0, state=state, last_state=ns(terminated=None))
    return ns(
        metadata=ns(
            name="demo-api-1",
            namespace="demo",
            uid=uid,
            labels={"opspilot.application": "demo-api"},
            creation_timestamp=T,
        ),
        spec=ns(node_name="local-control-plane"),
        status=ns(phase="Running", reason=None, container_statuses=[status]),
    )


CRASHING = {"type": "MODIFIED", "object": make_pod(crashing=True)}


def no_stream() -> Iterator[dict[str, Any] | None]:
    return iter(())


def test_crashing_pod_publishes_oom_and_crash_loop() -> None:
    sink = InMemoryEventSink()
    collector = KubernetesPodCollector(no_stream, sink)
    assert collector.handle(CRASHING) == 2
    assert {e.event_type for e in sink.recent()} == {"k8s.crash_loop_back_off", "k8s.container_oom_killed"}


def test_deleted_pods_are_ignored() -> None:
    sink = InMemoryEventSink()
    collector = KubernetesPodCollector(no_stream, sink)
    assert collector.handle({"type": "DELETED", "object": make_pod(crashing=True)}) == 0
    assert sink.recent() == []


def test_healthy_pod_publishes_nothing() -> None:
    sink = InMemoryEventSink()
    collector = KubernetesPodCollector(no_stream, sink)
    assert collector.handle({"type": "ADDED", "object": make_pod(crashing=False)}) == 0


def test_same_snapshot_is_stored_once() -> None:
    sink = InMemoryEventSink()
    collector = KubernetesPodCollector(no_stream, sink)
    assert collector.handle(CRASHING) == 2
    assert collector.handle(CRASHING) == 0
    assert len(sink.recent()) == 2


def test_consume_stops_when_asked() -> None:
    sink = InMemoryEventSink()
    collector = KubernetesPodCollector(no_stream, sink)
    other = {"type": "MODIFIED", "object": make_pod(crashing=True, uid="uid-2")}
    collector.consume(iter([CRASHING, None, other]), should_stop=lambda: len(sink.recent()) >= 2)
    assert len(sink.recent()) == 2


def test_reconnects_after_stream_failure_without_duplicates() -> None:
    sink = InMemoryEventSink()
    calls = {"n": 0}
    stop = {"value": False}

    def stream() -> Iterator[dict[str, Any] | None]:
        calls["n"] += 1
        yield CRASHING
        if calls["n"] == 1:
            raise OSError("watch broke")
        stop["value"] = True

    collector = KubernetesPodCollector(stream, sink, retry_seconds=0, sleep=lambda seconds: None)
    collector.run_forever(should_stop=lambda: stop["value"])

    assert calls["n"] == 2
    assert len(sink.recent()) == 2  # the replayed snapshot was deduplicated


def test_sink_failure_is_retried_after_reconnect() -> None:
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
    calls = {"n": 0}
    stop = {"value": False}

    def stream() -> Iterator[dict[str, Any] | None]:
        calls["n"] += 1
        yield CRASHING
        if calls["n"] >= 2:
            stop["value"] = True

    collector = KubernetesPodCollector(stream, sink, retry_seconds=0, sleep=lambda seconds: None)
    collector.run_forever(should_stop=lambda: stop["value"])

    assert calls["n"] == 2
    assert len(sink.recent()) == 2