"""Unit tests for RedisEventSink using an in-process fake Redis."""

import json

import fakeredis
import pytest
from redis import RedisError

from app.events.models import EventSource, OpsEvent
from app.events.sink import QUEUE_KEY, RECENT_KEY, RedisEventSink


def make_event(key: str) -> OpsEvent:
    return OpsEvent(
        source=EventSource.GITHUB,
        event_type="github.push",
        application_id="demo-api",
        environment="staging",
        dedup_key=key,
    )


@pytest.fixture
def client() -> fakeredis.FakeRedis:
    return fakeredis.FakeRedis(decode_responses=True)


def test_publish_enqueues_and_records_recent(client: fakeredis.FakeRedis) -> None:
    sink = RedisEventSink(client)
    assert sink.publish(make_event("k1")) is True
    assert client.llen(QUEUE_KEY) == 1
    assert client.llen(RECENT_KEY) == 1
    envelope = json.loads(client.lindex(QUEUE_KEY, 0))
    assert envelope["attempts"] == 0
    assert envelope["event"]["dedup_key"] == "k1"


def test_duplicate_is_rejected_and_not_queued_twice(client: fakeredis.FakeRedis) -> None:
    sink = RedisEventSink(client)
    assert sink.publish(make_event("k1")) is True
    assert sink.publish(make_event("k1")) is False
    assert client.llen(QUEUE_KEY) == 1


def test_recent_returns_newest_first(client: fakeredis.FakeRedis) -> None:
    sink = RedisEventSink(client)
    sink.publish(make_event("k1"))
    sink.publish(make_event("k2"))
    assert [e.dedup_key for e in sink.recent()] == ["k2", "k1"]


def test_recent_list_is_bounded(client: fakeredis.FakeRedis) -> None:
    sink = RedisEventSink(client, recent_max=2)
    for key in ("k1", "k2", "k3"):
        sink.publish(make_event(key))
    assert [e.dedup_key for e in sink.recent()] == ["k3", "k2"]


def test_dedup_key_expires(client: fakeredis.FakeRedis) -> None:
    sink = RedisEventSink(client, dedup_ttl_seconds=60)
    sink.publish(make_event("k1"))
    ttl = client.ttl("opspilot:dedup:k1")
    assert 0 < ttl <= 60


def test_failed_enqueue_releases_dedup_key(
    client: fakeredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    sink = RedisEventSink(client)

    def boom(*args: object, **kwargs: object) -> None:
        raise RedisError("down")

    monkeypatch.setattr(client, "pipeline", boom)
    with pytest.raises(RedisError):
        sink.publish(make_event("k1"))
    assert client.exists("opspilot:dedup:k1") == 0