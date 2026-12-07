"""Tests for the event worker pool: events are processed at the same time, exactly once (Step 43)."""

import json
import threading
import time

import fakeredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.events.models import EventSource, OpsEvent
from app.events.pool import EventWorkerPool
from app.events.sink import DEAD_KEY, PROCESSING_KEY, QUEUE_KEY, RETRY_KEY, RedisEventSink, make_envelope
from app.events.worker import EventWorker


# fakeredis waits for a blocking read by looping and uses a CPU core for it; a real Redis blocks inside the server.
# The tests poll instead (block_seconds=0, 50 ms pause), so they stay fast and stable.
NO_BLOCK = 0


def make_event(key: str, application_id: str = "demo-api") -> OpsEvent:
    return OpsEvent(
        source=EventSource.KUBERNETES,
        event_type="k8s.crash_loop_back_off",
        application_id=application_id,
        environment="staging",
        severity_hint="error",
        dedup_key=key,
    )


@pytest.fixture
def client() -> fakeredis.FakeRedis:
    return fakeredis.FakeRedis(decode_responses=True)


def test_events_are_handled_at_the_same_time(client: fakeredis.FakeRedis) -> None:
    sink = RedisEventSink(client)
    for number in range(3):
        sink.publish(make_event(f"k{number}", f"app-{number}"))
    barrier = threading.Barrier(3, timeout=10)  # all three handlers must be inside at the same moment
    seen: list[str] = []
    lock = threading.Lock()

    def handler(event: OpsEvent) -> None:
        barrier.wait()
        with lock:
            seen.append(event.application_id)

    pool = EventWorkerPool(EventWorker(client, handler=handler), concurrency=3, block_seconds=NO_BLOCK)
    pool.start()
    try:
        assert pool.wait_until_drained(15) is True
    finally:
        assert pool.stop(10) is True
    assert sorted(seen) == ["app-0", "app-1", "app-2"]
    assert barrier.broken is False


def test_every_event_is_handled_exactly_once(client: fakeredis.FakeRedis) -> None:
    sink = RedisEventSink(client)
    for number in range(120):
        sink.publish(make_event(f"k{number}", f"app-{number % 8}"))
    counts: dict[str, int] = {}
    lock = threading.Lock()

    def handler(event: OpsEvent) -> None:
        with lock:
            counts[event.event_id] = counts.get(event.event_id, 0) + 1

    pool = EventWorkerPool(EventWorker(client, handler=handler), concurrency=8, block_seconds=NO_BLOCK)
    pool.start()
    try:
        assert pool.wait_until_drained(20) is True
    finally:
        assert pool.stop(10) is True
    assert len(counts) == 120
    assert set(counts.values()) == {1}
    assert client.llen(QUEUE_KEY) == 0 and client.llen(PROCESSING_KEY) == 0
    assert pool.stats().taken == 120


def test_a_slow_event_does_not_block_the_others(client: fakeredis.FakeRedis) -> None:
    sink = RedisEventSink(client)
    sink.publish(make_event("slow", "slow-app"))
    for number in range(10):
        sink.publish(make_event(f"fast{number}", "fast-app"))
    release = threading.Event()
    fast_done = threading.Event()
    fast_count = {"n": 0}
    lock = threading.Lock()

    def handler(event: OpsEvent) -> None:
        if event.application_id == "slow-app":
            release.wait(10)
            return
        with lock:
            fast_count["n"] += 1
            if fast_count["n"] == 10:
                fast_done.set()

    pool = EventWorkerPool(EventWorker(client, handler=handler), concurrency=3, block_seconds=NO_BLOCK)
    pool.start()
    try:
        assert fast_done.wait(10)  # all fast events finished while the slow one is still running
        assert client.llen(PROCESSING_KEY) == 1
    finally:
        release.set()
        assert pool.wait_until_drained(10) is True
        assert pool.stop(10) is True


def test_a_failing_event_is_retried_and_does_not_stop_the_pool(client: fakeredis.FakeRedis) -> None:
    sink = RedisEventSink(client)
    sink.publish(make_event("bad", "bad-app"))
    sink.publish(make_event("good", "good-app"))
    handled: list[str] = []

    def handler(event: OpsEvent) -> None:
        if event.application_id == "bad-app":
            raise RuntimeError("handler broke")
        handled.append(event.application_id)

    worker = EventWorker(client, handler=handler, max_attempts=2, retry_base_seconds=0.01)
    pool = EventWorkerPool(worker, concurrency=2, block_seconds=NO_BLOCK)
    pool.start()
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and client.llen(DEAD_KEY) == 0:
            time.sleep(0.05)
    finally:
        assert pool.stop(10) is True
    assert handled == ["good-app"]
    assert client.llen(DEAD_KEY) == 1
    assert json.loads(client.lrange(DEAD_KEY, 0, 0)[0])["attempts"] == 2
    assert client.zcard(RETRY_KEY) == 0


def test_stuck_events_are_requeued_once_at_start(client: fakeredis.FakeRedis) -> None:
    client.lpush(PROCESSING_KEY, make_envelope(make_event("stuck")))
    seen: list[str] = []
    pool = EventWorkerPool(EventWorker(client, handler=lambda e: seen.append(e.dedup_key)), concurrency=2)
    assert pool.start() == 1
    try:
        assert pool.wait_until_drained(10) is True
    finally:
        assert pool.stop(10) is True
    assert seen == ["stuck"]
    with pytest.raises(RuntimeError):
        pool.start()  # a pool is started once


def test_a_redis_error_does_not_end_the_threads() -> None:
    class FlakyClient:
        """Fails for the first calls, then behaves like a real (fake) Redis."""

        def __init__(self, inner: fakeredis.FakeRedis) -> None:
            self.inner = inner
            self.failures = 3
            self.lock = threading.Lock()

        def __getattr__(self, name: str):  # noqa: ANN204
            return getattr(self.inner, name)

        def zrangebyscore(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN201
            with self.lock:
                if self.failures > 0:
                    self.failures -= 1
                    raise RedisConnectionError("down")
            return self.inner.zrangebyscore(*args, **kwargs)

    inner = fakeredis.FakeRedis(decode_responses=True)
    RedisEventSink(inner).publish(make_event("after-outage"))
    seen: list[str] = []
    worker = EventWorker(FlakyClient(inner), handler=lambda e: seen.append(e.dedup_key))  # type: ignore[arg-type]
    pool = EventWorkerPool(worker, concurrency=2, block_seconds=NO_BLOCK, error_pause_seconds=0.01)
    pool.start()
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not seen:
            time.sleep(0.05)
    finally:
        assert pool.stop(10) is True
    assert seen == ["after-outage"]
    assert pool.stats().errors == 3


def test_start_fails_if_redis_is_down() -> None:
    class DeadClient:
        def lmove(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN201
            raise RedisConnectionError("down")

    pool = EventWorkerPool(EventWorker(DeadClient(), handler=lambda e: None), concurrency=2)  # type: ignore[arg-type]
    with pytest.raises(RedisConnectionError):
        pool.start()
    assert pool.stats().threads == 0


def test_stop_returns_false_when_a_handler_does_not_finish(client: fakeredis.FakeRedis) -> None:
    RedisEventSink(client).publish(make_event("long"))
    entered = threading.Event()
    release = threading.Event()

    def handler(event: OpsEvent) -> None:
        entered.set()
        release.wait(10)

    pool = EventWorkerPool(EventWorker(client, handler=handler), concurrency=1, block_seconds=NO_BLOCK)
    pool.start()
    assert entered.wait(5)
    assert pool.stop(0.2) is False
    release.set()
    assert pool.stop(10) is True


@pytest.mark.parametrize("concurrency", [0, 33])
def test_invalid_concurrency_is_refused(client: fakeredis.FakeRedis, concurrency: int) -> None:
    with pytest.raises(ValueError):
        EventWorkerPool(EventWorker(client, handler=lambda e: None), concurrency=concurrency)
