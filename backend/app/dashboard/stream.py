"""Live updates with Server-Sent Events (SSE): one long HTTP response that sends a message when something changes.

Why SSE and not WebSocket: the dashboard only needs data from the server to the browser, SSE is plain HTTP
(the login check, CORS and proxies work as usual), and the browser reconnects by itself.

Safety limits, all in settings: a few clients at a time, a stream ends after DASHBOARD_STREAM_MAX_SECONDS
(the client reconnects, which checks the login again), and while a stream is open the user is checked on every
look, so a disabled user or an expired token is cut off within one poll.
"""

import asyncio
import json
import logging
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable

from app.dashboard.models import Overview

logger = logging.getLogger("opspilot.dashboard")

RECONNECT_MILLISECONDS = 5000


class StreamLimiter:
    """Counts open streams. A slot is a lease with a deadline, so a stream that never started cannot block others for ever."""

    def __init__(self, max_clients: int, lease_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._max = max_clients
        self._lease = lease_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._leases: dict[int, float] = {}
        self._next = 0

    def acquire(self) -> int | None:
        """A lease number, or None if too many streams are open."""
        with self._lock:
            now = self._clock()
            self._leases = {n: deadline for n, deadline in self._leases.items() if deadline > now}
            if len(self._leases) >= self._max:
                return None
            self._next += 1
            self._leases[self._next] = now + self._lease
            return self._next

    def release(self, lease: int) -> None:
        """Give a slot back. Doing it twice is harmless."""
        with self._lock:
            self._leases.pop(lease, None)

    @property
    def active(self) -> int:
        with self._lock:
            now = self._clock()
            return sum(1 for deadline in self._leases.values() if deadline > now)


def sse_message(event: str, data: str, event_id: str | None = None) -> str:
    """One SSE message. event and event_id are written by this code (never by a user)."""
    lines = []
    if event_id:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    lines.extend(f"data: {part}" for part in (data.splitlines() or [""]))
    return "\n".join(lines) + "\n\n"


async def overview_stream(
    *,
    is_disconnected: Callable[[], Awaitable[bool]],
    load_overview: Callable[[], Awaitable[Overview]],
    still_allowed: Callable[[], Awaitable[bool]],
    release: Callable[[], None],
    poll_seconds: float,
    max_seconds: float,
    heartbeat_seconds: float,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> AsyncIterator[str]:
    """Messages: "overview" (the full summary, when it changed), "error" (data not available), "bye" (the server ends the stream).

    A line that starts with a colon is a comment: it keeps the connection alive and the browser ignores it.
    """
    started = clock()
    last_sent = started
    last_version: str | None = None
    failing = False
    try:
        yield f"retry: {RECONNECT_MILLISECONDS}\n\n"
        while True:
            if await is_disconnected():
                return
            now = clock()
            if now - started >= max_seconds:
                yield sse_message("bye", json.dumps({"reason": "max_duration"}))
                return
            if not await still_allowed():
                yield sse_message("bye", json.dumps({"reason": "login"}))
                return
            try:
                overview = await load_overview()
            except Exception as exc:  # noqa: BLE001 - a broken database must not end the stream; say it once and try again
                if not failing:
                    logger.warning("Dashboard stream: the data could not be read (%s)", type(exc).__name__)
                    yield sse_message("error", json.dumps({"message": "The dashboard data is not available"}))
                    last_sent = now
                failing = True
                last_version = None
            else:
                failing = False
                if overview.version != last_version:
                    last_version = overview.version
                    last_sent = now
                    yield sse_message("overview", overview.model_dump_json(), event_id=overview.version)
                elif now - last_sent >= heartbeat_seconds:
                    last_sent = now
                    yield ": keepalive\n\n"
            await sleep(poll_seconds)
    finally:
        release()
