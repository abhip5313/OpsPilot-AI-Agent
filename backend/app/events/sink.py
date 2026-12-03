"""Event storage with deduplication.

InMemoryEventSink keeps events in process memory (default, used by tests).
RedisEventSink stores events in Redis so they survive restarts and can be
processed by a separate worker (see app/events/worker.py).
"""

import json
import threading
from collections import OrderedDict, deque
from typing import Any, Protocol

from redis import Redis

from app.events.models import OpsEvent

KEY_PREFIX = "opspilot"
QUEUE_KEY = f"{KEY_PREFIX}:events:queue"
PROCESSING_KEY = f"{KEY_PREFIX}:events:processing"
RETRY_KEY = f"{KEY_PREFIX}:events:retry"
DEAD_KEY = f"{KEY_PREFIX}:events:dead"
RECENT_KEY = f"{KEY_PREFIX}:events:recent"
DEDUP_PREFIX = f"{KEY_PREFIX}:dedup:"


class EventSink(Protocol):
    """Where accepted events go."""

    def publish(self, event: OpsEvent) -> bool:
        """Store the event. Return True if new, False if it was a duplicate."""
        ...

    def recent(self, limit: int = 50) -> list[OpsEvent]:
        """Return the newest events first."""
        ...


def make_envelope(event: OpsEvent, attempts: int = 0, last_error: str | None = None) -> str:
    """Serialize an event plus its retry bookkeeping into one JSON string."""
    body: dict[str, Any] = {
        "attempts": attempts,
        "last_error": last_error,
        "event": json.loads(event.model_dump_json()),
    }
    return json.dumps(body)


class InMemoryEventSink:
    """Thread-safe, size-bounded in-memory event store."""

    def __init__(self, max_events: int = 1000, max_dedup_keys: int = 5000) -> None:
        self._events: deque[OpsEvent] = deque(maxlen=max_events)
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._max_dedup_keys = max_dedup_keys
        self._lock = threading.Lock()

    def publish(self, event: OpsEvent) -> bool:
        with self._lock:
            if event.dedup_key in self._seen:
                return False
            self._seen[event.dedup_key] = None
            while len(self._seen) > self._max_dedup_keys:
                self._seen.popitem(last=False)
            self._events.append(event)
            return True

    def recent(self, limit: int = 50) -> list[OpsEvent]:
        with self._lock:
            return list(reversed(self._events))[:limit]


class RedisEventSink:
    """Redis-backed sink: deduplicates, enqueues for the worker, keeps a recent list.

    Redis errors (redis.RedisError) are NOT swallowed. The webhook endpoint turns
    them into HTTP 503 so GitHub can redeliver the event later.
    """

    def __init__(
        self,
        client: Redis,
        dedup_ttl_seconds: int = 86400,
        recent_max: int = 1000,
    ) -> None:
        self._client = client
        self._dedup_ttl = dedup_ttl_seconds
        self._recent_max = recent_max

    def ping(self) -> bool:
        """Return True if Redis answers."""
        return bool(self._client.ping())

    def publish(self, event: OpsEvent) -> bool:
        dedup_key = DEDUP_PREFIX + event.dedup_key
        # SET NX: only the first caller for this key wins, even across processes.
        is_new = self._client.set(dedup_key, "1", nx=True, ex=self._dedup_ttl)
        if not is_new:
            return False
        try:
            pipe = self._client.pipeline(transaction=True)
            pipe.lpush(QUEUE_KEY, make_envelope(event))
            pipe.lpush(RECENT_KEY, event.model_dump_json())
            pipe.ltrim(RECENT_KEY, 0, self._recent_max - 1)
            pipe.execute()
        except Exception:
            # Nothing was stored, so free the dedup key; a redelivery must be accepted.
            self._client.delete(dedup_key)
            raise
        return True

    def recent(self, limit: int = 50) -> list[OpsEvent]:
        raw_items = self._client.lrange(RECENT_KEY, 0, max(limit, 1) - 1)
        return [OpsEvent.model_validate_json(item) for item in raw_items]