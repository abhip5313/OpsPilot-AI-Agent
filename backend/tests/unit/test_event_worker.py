"""Unit tests for the event worker: success, retry, dead letter, recovery."""

import json

import fakeredis
import pytest

from app.events.models import EventSource, OpsEvent
from app.events.sink import DEAD_KEY, PROCESSING_KEY, QUEUE_KEY, RETRY_KEY, RedisEventSink
from app.events.worker import EventWorker


class Clock:
    """A clock the test can move forward."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make_event(key: str = "k1") -> OpsEvent:
    return OpsEvent(
        source=EventSource.GITHUB,
        event_type="github.workflow_run",
        application_id="demo-api",
        environment="staging",
        severity_hint="error",
        dedup_key=key,
    )


@pytest.fixture
def client() -> fakeredis.FakeRedis:
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture
def clock() -> Clock:
    return Clock()


def failing(event: OpsEvent) -> None:
    raise RuntimeError("handler broke")


def test_empty_queue_returns_false(client: fakeredis.FakeRedis, clock: Clock) -> None:
    worker = EventWorker(client, handler=lambda e: None, clock=clock)
    assert worker.process_one() is False


def test_successful_event_is_removed_everywhere(client: fakeredis.FakeRedis, clock: Clock) -> None:
    RedisEventSink(client).publish(make_event())
    seen: list[str] = []
    worker = EventWorker(client, handler=lambda e: seen.append(e.dedup_key), clock=clock)
    assert worker.process_one() is True
    assert seen == ["k1"]
    assert client.llen(QUEUE_KEY) == 0
    assert client.llen(PROCESSING_KEY) == 0
    assert client.zcard(RETRY_KEY) == 0
    assert client.llen(DEAD_KEY) == 0


def test_failure_schedules_retry_with_backoff(client: fakeredis.FakeRedis, clock: Clock) -> None:
    RedisEventSink(client).publish(make_event())
    worker = EventWorker(client, handler=failing, max_attempts=3, retry_base_seconds=5, clock=clock)
    worker.process_one()

    assert client.llen(PROCESSING_KEY) == 0
    assert client.zcard(RETRY_KEY) == 1
    raw, score = client.zrange(RETRY_KEY, 0, -1, withscores=True)[0]
    assert score == pytest.approx(clock.now + 5)
    envelope = json.loads(raw)
    assert envelope["attempts"] == 1
    assert "handler broke" in envelope["last_error"]


def test_retry_is_not_taken_before_its_time(client: fakeredis.FakeRedis, clock: Clock) -> None:
    RedisEventSink(client).publish(make_event())
    worker = EventWorker(client, handler=failing, retry_base_seconds=5, clock=clock)
    worker.process_one()
    clock.now += 4
    assert worker.promote_due_retries() == 0
    assert worker.process_one() is False


def test_event_is_dead_lettered_after_max_attempts(client: fakeredis.FakeRedis, clock: Clock) -> None:
    RedisEventSink(client).publish(make_event())
    worker = EventWorker(client, handler=failing, max_attempts=3, retry_base_seconds=5, clock=clock)

    for _ in range(3):
        assert worker.process_one() is True
        clock.now += 100  # make the scheduled retry due

    assert client.llen(DEAD_KEY) == 1
    assert client.zcard(RETRY_KEY) == 0
    assert client.llen(QUEUE_KEY) == 0
    assert client.llen(PROCESSING_KEY) == 0
    dead = json.loads(client.lindex(DEAD_KEY, 0))
    assert dead["attempts"] == 3


def test_event_succeeds_on_second_try(client: fakeredis.FakeRedis, clock: Clock) -> None:
    RedisEventSink(client).publish(make_event())
    calls = {"n": 0}

    def flaky(event: OpsEvent) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("temporary")

    worker = EventWorker(client, handler=flaky, retry_base_seconds=5, clock=clock)
    worker.process_one()
    clock.now += 10
    assert worker.process_one() is True
    assert calls["n"] == 2
    assert client.llen(DEAD_KEY) == 0
    assert client.zcard(RETRY_KEY) == 0


def test_corrupt_message_goes_to_dead_letter(client: fakeredis.FakeRedis, clock: Clock) -> None:
    client.lpush(QUEUE_KEY, "this is not json")
    worker = EventWorker(client, handler=lambda e: None, clock=clock)
    assert worker.process_one() is True
    assert client.llen(DEAD_KEY) == 1
    assert client.llen(PROCESSING_KEY) == 0


def test_requeue_stuck_recovers_processing_items(client: fakeredis.FakeRedis, clock: Clock) -> None:
    RedisEventSink(client).publish(make_event())
    client.lmove(QUEUE_KEY, PROCESSING_KEY, "RIGHT", "LEFT")  # simulate a crash mid-processing
    worker = EventWorker(client, handler=lambda e: None, clock=clock)
    assert worker.requeue_stuck() == 1
    assert client.llen(QUEUE_KEY) == 1
    assert client.llen(PROCESSING_KEY) == 0