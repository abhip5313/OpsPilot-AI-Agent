"""Worker that takes events from the Redis queue and processes them with retries.

Flow for one event:
    queue --(atomic move)--> processing --> handler OK     -> removed
                                        \-> handler fails  -> retry set (backoff)
                                                              after max attempts -> dead list
"""

import json
import logging
import time
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError
from redis import Redis

from app.core.audit import audit_event
from app.events.models import OpsEvent
from app.events.sink import DEAD_KEY, PROCESSING_KEY, QUEUE_KEY, RETRY_KEY

logger = logging.getLogger("opspilot.worker")

EventHandler = Callable[[OpsEvent], None]
MAX_ERROR_CHARS = 300


def log_event_handler(event: OpsEvent) -> None:
    """Default handler: record that the event was processed.

    Module 4 replaces this with incident detection and analysis.
    """
    audit_event(
        "event_processed",
        event_id=event.event_id,
        event_type=event.event_type,
        application_id=event.application_id,
        severity=event.severity_hint,
    )


class EventWorker:
    """Processes queued events one at a time with retry and dead-letter handling."""

    def __init__(
        self,
        client: Redis,
        handler: EventHandler = log_event_handler,
        max_attempts: int = 3,
        retry_base_seconds: float = 5.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client = client
        self._handler = handler
        self._max_attempts = max_attempts
        self._retry_base = retry_base_seconds
        self._clock = clock

    # ---- recovery and scheduling ----

    def requeue_stuck(self) -> int:
        """Move events left in 'processing' (a crashed worker) back to the queue.

        Call once at startup. Safe only while a single worker runs.
        """
        moved = 0
        while self._client.lmove(PROCESSING_KEY, QUEUE_KEY, "LEFT", "RIGHT") is not None:
            moved += 1
        return moved

    def is_idle(self) -> bool:
        """True if nothing is waiting in the queue or being processed (events in the retry set are not counted)."""
        return self._client.llen(QUEUE_KEY) == 0 and self._client.llen(PROCESSING_KEY) == 0

    def promote_due_retries(self) -> int:
        """Move retry entries whose time has come back to the queue."""
        due = self._client.zrangebyscore(RETRY_KEY, "-inf", self._clock())
        promoted = 0
        for raw in due:
            # ZREM returns 1 only for the caller that removed it, so no duplicates.
            if self._client.zrem(RETRY_KEY, raw) == 1:
                self._client.lpush(QUEUE_KEY, raw)
                promoted += 1
        return promoted

    # ---- processing ----

    def process_one(self, block_seconds: int = 0) -> bool:
        """Process at most one event. Return True if an event was taken from the queue.

        block_seconds > 0 waits up to that long for an event; 0 does not wait.
        """
        self.promote_due_retries()
        if block_seconds > 0:
            raw = self._client.blmove(QUEUE_KEY, PROCESSING_KEY, block_seconds, "RIGHT", "LEFT")
        else:
            raw = self._client.lmove(QUEUE_KEY, PROCESSING_KEY, "RIGHT", "LEFT")
        if raw is None:
            return False

        raw_text = raw if isinstance(raw, str) else raw.decode("utf-8")
        try:
            envelope: dict[str, Any] = json.loads(raw_text)
            event = OpsEvent.model_validate(envelope["event"])
            attempts = int(envelope.get("attempts", 0))
        except (ValueError, KeyError, TypeError, ValidationError) as exc:
            self._dead_letter_corrupt(raw_text, f"unreadable event: {type(exc).__name__}")
            return True

        try:
            self._handler(event)
        except Exception as exc:  # noqa: BLE001 - any handler failure must be retried
            self._handle_failure(raw_text, envelope, event, attempts + 1, exc)
        else:
            self._client.lrem(PROCESSING_KEY, 1, raw_text)
        return True

    def run_forever(self, should_stop: Callable[[], bool] = lambda: False) -> None:
        """Loop until should_stop() is True. Waits 1 second at a time for new events."""
        recovered = self.requeue_stuck()
        if recovered:
            logger.warning("Recovered %d stuck event(s) from a previous run", recovered)
        while not should_stop():
            self.process_one(block_seconds=1)

    # ---- failure handling ----

    def _handle_failure(
        self,
        raw_text: str,
        envelope: dict[str, Any],
        event: OpsEvent,
        attempts: int,
        error: Exception,
    ) -> None:
        message = f"{type(error).__name__}: {error}"[:MAX_ERROR_CHARS]
        envelope["attempts"] = attempts
        envelope["last_error"] = message
        updated = json.dumps(envelope)

        pipe = self._client.pipeline(transaction=True)
        if attempts >= self._max_attempts:
            pipe.lpush(DEAD_KEY, updated)
            outcome = "event_dead_lettered"
        else:
            delay = self._retry_base * (2 ** (attempts - 1))
            pipe.zadd(RETRY_KEY, {updated: self._clock() + delay})
            outcome = "event_retry_scheduled"
        pipe.lrem(PROCESSING_KEY, 1, raw_text)
        pipe.execute()

        audit_event(
            outcome,
            event_id=event.event_id,
            application_id=event.application_id,
            attempts=attempts,
            error=message,
        )

    def _dead_letter_corrupt(self, raw_text: str, reason: str) -> None:
        pipe = self._client.pipeline(transaction=True)
        pipe.lpush(DEAD_KEY, json.dumps({"attempts": 0, "last_error": reason, "raw": raw_text[:1000]}))
        pipe.lrem(PROCESSING_KEY, 1, raw_text)
        pipe.execute()
        audit_event("event_dead_lettered", reason=reason)