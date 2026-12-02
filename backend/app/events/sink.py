"""Event storage with deduplication.

InMemoryEventSink is used for now. Step 10 adds a Redis-backed sink that
implements the same EventSink interface.
"""

import threading
from collections import OrderedDict, deque
from typing import Protocol

from app.events.models import OpsEvent


class EventSink(Protocol):
    """Where accepted events go."""

    def publish(self, event: OpsEvent) -> bool:
        """Store the event. Return True if new, False if it was a duplicate."""
        ...

    def recent(self, limit: int = 50) -> list[OpsEvent]:
        """Return the newest events first."""
        ...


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
