"""A pool of event threads: events of many applications are processed at the same time (Step 43).

Every thread runs EventWorker.process_one in a loop. Redis moves an event from the queue to the processing list in ONE
atomic command, so two threads never get the same event. The incident store records events under a lock, so events of
one application that arrive together still end up in one incident. Retry and dead-letter handling is the one of the
EventWorker.

Rules:
- Events that were left in 'processing' by a crash are moved back ONCE, before the threads start. (This is only safe
  because no other worker process runs: see the known limits.)
- A Redis error in a thread is logged (only the exception type) and the thread waits a moment and tries again. It never
  ends the thread and never ends the process.
- stop() lets every thread finish the event it holds, and waits for them for a limited time.
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from redis.exceptions import RedisError

from app.events.worker import EventWorker

logger = logging.getLogger("opspilot.pool")

MAX_CONCURRENCY = 32
ERROR_PAUSE_SECONDS = 2.0


@dataclass(frozen=True)
class PoolStats:
    """Counters of a pool (since it started)."""

    threads: int
    taken: int  # events taken from the queue (processed, retried or dead-lettered)
    errors: int  # Redis or unexpected errors in a thread loop


class EventWorkerPool:
    """N threads that work on the same Redis queue."""

    def __init__(
        self,
        worker: EventWorker,
        concurrency: int = 4,
        block_seconds: int = 1,
        error_pause_seconds: float = ERROR_PAUSE_SECONDS,
    ) -> None:
        if not 1 <= concurrency <= MAX_CONCURRENCY:
            raise ValueError(f"concurrency must be between 1 and {MAX_CONCURRENCY}")
        if block_seconds < 0:
            raise ValueError("block_seconds must not be negative")
        self._worker = worker
        self._concurrency = concurrency
        self._block_seconds = block_seconds
        self._error_pause = error_pause_seconds
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._taken = 0
        self._errors = 0
        self._started = False

    # ---- life cycle ----

    def start(self) -> int:
        """Move stuck events back to the queue and start the threads. Return the number of recovered events.

        Raises:
            RuntimeError: the pool was started before.
            redis.exceptions.RedisError: Redis cannot be reached (nothing was started).
        """
        if self._started:
            raise RuntimeError("The pool was started already")
        recovered = self._worker.requeue_stuck()
        if recovered:
            logger.warning("Recovered %d stuck event(s) from a previous run", recovered)
        self._started = True
        for number in range(self._concurrency):
            thread = threading.Thread(target=self._loop, name=f"opspilot-event-{number + 1}", daemon=True)
            self._threads.append(thread)
            thread.start()
        return recovered

    def stop(self, timeout_seconds: float = 30.0) -> bool:
        """Ask the threads to stop and wait. True if every thread ended in time."""
        self._stop.set()
        deadline = time.monotonic() + timeout_seconds
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        alive = [thread.name for thread in self._threads if thread.is_alive()]
        if alive:
            logger.warning("%d event thread(s) did not stop in time", len(alive))
        return not alive

    def run_until(self, should_stop: Callable[[], bool], check_seconds: float = 0.5) -> bool:
        """Start, wait until should_stop() is true, then stop. True if all threads ended in time."""
        self.start()
        try:
            while not should_stop():
                time.sleep(check_seconds)
        finally:
            stopped = self.stop()
        return stopped

    def stats(self) -> PoolStats:
        with self._lock:
            return PoolStats(len(self._threads), self._taken, self._errors)

    def wait_until_drained(self, timeout_seconds: float, poll_seconds: float = 0.05) -> bool:
        """For tests and shutdown scripts: wait until the queue and the processing list are empty.

        An event stays in the processing list until its handler has finished, so an empty list means all done.
        """
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if self._worker.is_idle():
                return True
            time.sleep(poll_seconds)
        return False

    # ---- one thread ----

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                took = self._worker.process_one(block_seconds=self._block_seconds)
                if took:
                    with self._lock:
                        self._taken += 1
                elif self._block_seconds == 0:
                    self._stop.wait(0.05)  # no blocking read: do not spin
            except RedisError as exc:
                self._note_error(type(exc).__name__)
            except Exception as exc:  # noqa: BLE001 - one bad moment must not end a thread
                self._note_error(type(exc).__name__)

    def _note_error(self, kind: str) -> None:
        with self._lock:
            self._errors += 1
        logger.warning("Event thread error (%s); trying again", kind)
        self._stop.wait(self._error_pause)
