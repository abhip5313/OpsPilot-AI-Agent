"""Background jobs for the incident engine (Step 43).

After an event is recorded in an incident, the engine still has two slow jobs: the alert (a webhook, up to 5 seconds)
and the root cause analysis (reads a cluster, Loki and Prometheus). They must not hold the event thread, because one
slow cluster would delay the events of all other applications.

Rules:
- At most `workers` jobs run at the same time and at most `max_pending` wait. If the waiting room is full, the job runs
  in the thread that submitted it (back pressure): a job is NEVER dropped, because an alert must not get lost.
- Jobs with the same key (the incident id) never run at the same time, so two events of one incident cannot start two
  analyses together: the second one waits, then sees the first analysis and skips itself (minimum interval).
- A job that raises is logged (only the exception type) and never reaches the caller.
- After shutdown() a job runs in the caller's thread.
"""

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Literal, Protocol

logger = logging.getLogger("opspilot.background")

Job = Callable[[], None]
Placement = Literal["queued", "inline"]

MAX_WORKERS = 64
MAX_PENDING = 10_000


class JobRunner(Protocol):
    """What the incident engine needs to run its follow-up jobs."""

    def submit(self, job: Job, key: str | None = None) -> Placement: ...


class _KeyedLocks:
    """One lock per key. A lock is forgotten when nobody uses it, so the table cannot grow without limit."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, tuple[threading.Lock, int]] = {}

    def acquire(self, key: str) -> None:
        with self._guard:
            lock, users = self._locks.get(key, (threading.Lock(), 0))
            self._locks[key] = (lock, users + 1)
        lock.acquire()

    def release(self, key: str) -> None:
        with self._guard:
            lock, users = self._locks[key]
            if users <= 1:
                del self._locks[key]
            else:
                self._locks[key] = (lock, users - 1)
        lock.release()

    def size(self) -> int:
        with self._guard:
            return len(self._locks)


def _run_safely(job: Job) -> None:
    try:
        job()
    except Exception as exc:  # noqa: BLE001 - a follow-up job must never break event processing
        logger.warning("Background job failed (%s)", type(exc).__name__)


class InlineRunner:
    """Runs the job at once in the calling thread. This is the default, and what the tests of Step 37 to 42 use."""

    def submit(self, job: Job, key: str | None = None) -> Placement:
        _run_safely(job)
        return "inline"


class BackgroundRunner:
    """A bounded thread pool with per-key ordering and caller-runs back pressure."""

    def __init__(self, workers: int = 4, max_pending: int = 50) -> None:
        if not 1 <= workers <= MAX_WORKERS:
            raise ValueError(f"workers must be between 1 and {MAX_WORKERS}")
        if not 1 <= max_pending <= MAX_PENDING:
            raise ValueError(f"max_pending must be between 1 and {MAX_PENDING}")
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="opspilot-bg")
        self._room = threading.BoundedSemaphore(workers + max_pending)
        self._keys = _KeyedLocks()
        self._state = threading.Lock()
        self._closed = False
        self._active = 0
        self._idle = threading.Condition(self._state)
        self._queued_total = 0
        self._inline_total = 0

    def submit(self, job: Job, key: str | None = None) -> Placement:
        with self._state:
            closed = self._closed
        if closed or not self._room.acquire(blocking=False):
            with self._state:
                self._inline_total += 1
            self._execute(job, key)
            return "inline"

        with self._state:
            self._active += 1
            self._queued_total += 1
        try:
            self._pool.submit(self._execute_and_release, job, key)
        except RuntimeError:  # the pool was shut down between the check and the submit
            self._finish()
            self._execute(job, key)
            return "inline"
        return "queued"

    def _execute(self, job: Job, key: str | None) -> None:
        if key is None:
            _run_safely(job)
            return
        self._keys.acquire(key)
        try:
            _run_safely(job)
        finally:
            self._keys.release(key)

    def _execute_and_release(self, job: Job, key: str | None) -> None:
        try:
            self._execute(job, key)
        finally:
            self._finish()

    def _finish(self) -> None:
        self._room.release()
        with self._idle:
            self._active -= 1
            if self._active <= 0:
                self._idle.notify_all()

    def pending(self) -> int:
        """Jobs that were queued and are not finished yet (running or waiting)."""
        with self._state:
            return self._active

    def stats(self) -> dict[str, int]:
        with self._state:
            return {"pending": self._active, "queued_total": self._queued_total, "inline_total": self._inline_total}

    def wait_idle(self, timeout_seconds: float) -> bool:
        """Wait until no queued job is left. True if idle, False if the time ran out."""
        with self._idle:
            return self._idle.wait_for(lambda: self._active <= 0, timeout=timeout_seconds)

    def shutdown(self, wait_seconds: float = 30.0) -> bool:
        """Stop taking new queued jobs and wait for the running ones. True if all jobs finished in time."""
        with self._state:
            self._closed = True
        finished = self.wait_idle(wait_seconds)
        self._pool.shutdown(wait=finished, cancel_futures=not finished)
        if not finished:
            logger.warning("Background jobs were still running at shutdown")
        return finished
