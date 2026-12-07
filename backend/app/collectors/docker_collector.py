"""Collect Docker engine events and publish them to the event sink.

Run:  python -m app.collectors.docker_collector
Requires EVENT_BACKEND=redis and a running Docker engine and Redis.
"""

import logging
import signal
import sys
import time
from collections.abc import Callable, Iterable
from types import FrameType
from typing import Any

import docker
from redis import Redis

from app.collectors.streams import stream_with_heartbeat
from app.core.audit import audit_event
from app.core.config import get_settings
from app.events.docker_events import docker_event_to_ops_event
from app.events.sink import EventSink, RedisEventSink
from app.registry.store import RegistryStore, SqlRegistryStore

logger = logging.getLogger("opspilot.collector")

# Opens a stream of raw Docker events, starting at `since` (unix seconds) or now if None.
# The stream may yield None as a heartbeat so the caller can check for shutdown.
EventStreamFactory = Callable[[int | None], Iterable[dict[str, Any] | None]]


class DockerEventCollector:
    """Reads Docker events, converts them, and publishes them. Reconnects on failure."""

    def __init__(
        self,
        stream_factory: EventStreamFactory,
        sink: EventSink,
        retry_seconds: float = 5.0,
        sleep: Callable[[float], None] = time.sleep,
        registry: RegistryStore | None = None,
    ) -> None:
        self._stream_factory = stream_factory
        self._sink = sink
        self._retry_seconds = retry_seconds
        self._sleep = sleep
        self._cursor: int | None = None
        self._registry = registry

    @property
    def cursor(self) -> int | None:
        """Time (unix seconds) of the newest Docker event seen so far."""
        return self._cursor

    def handle(self, raw: dict[str, Any]) -> bool:
        """Convert and publish one raw event. Return True if a new event was stored."""
        event_time = raw.get("time")
        if isinstance(event_time, int) and not isinstance(event_time, bool):
            # Updated before publishing: after a failure we re-read from this second,
            # and deduplication drops anything that was already stored.
            self._cursor = event_time if self._cursor is None else max(self._cursor, event_time)

        event = docker_event_to_ops_event(raw, self._registry)
        if event is None:
            return False
        stored = self._sink.publish(event)
        if stored:
            logger.info("Collected %s for %s", event.event_type, event.application_id)
            audit_event(
                "docker_event_collected",
                event_id=event.event_id,
                event_type=event.event_type,
                application_id=event.application_id,
                severity=event.severity_hint,
            )
        return stored

    def consume(self, events: Iterable[dict[str, Any] | None], should_stop: Callable[[], bool]) -> None:
        """Handle events until the stream ends or should_stop() becomes True."""
        for raw in events:
            if raw is not None:
                self.handle(raw)
            if should_stop():
                return

    def run_forever(self, should_stop: Callable[[], bool] = lambda: False) -> None:
        """Keep collecting until should_stop() is True; reconnect after any failure."""
        while not should_stop():
            try:
                self.consume(self._stream_factory(self._cursor), should_stop)
            except Exception as exc:  # noqa: BLE001 - a collector must survive any stream or sink failure
                logger.warning("Docker event stream failed (%s); retrying", type(exc).__name__)
            if not should_stop():
                self._sleep(self._retry_seconds)


def sdk_event_stream(client_factory: Callable[[], Any] = docker.from_env) -> EventStreamFactory:
    """Real event stream from the Docker SDK (blocking read runs in a background thread)."""

    def open_stream(since: int | None) -> Iterable[dict[str, Any] | None]:
        docker_client = client_factory()
        return stream_with_heartbeat(
            lambda: docker_client.events(decode=True, since=since, filters={"type": "container"})
        )

    return open_stream


def main() -> int:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(name)s | %(message)s")

    if settings.event_backend != "redis":
        logger.error("EVENT_BACKEND must be 'redis' for the collector (current: %s)", settings.event_backend)
        return 2

    client = Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=5)
    client.ping()  # fail fast if Redis is not running
    sink = RedisEventSink(client, dedup_ttl_seconds=settings.event_dedup_ttl_seconds)

    stopping = False

    def request_stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    registry = SqlRegistryStore(settings.database_url.get_secret_value(), seed_demo=True)
    collector = DockerEventCollector(sdk_event_stream(), sink, registry=registry)
    logger.info("Docker event collector started. Press Ctrl+C to stop.")
    collector.run_forever(should_stop=lambda: stopping)
    logger.info("Docker event collector stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())