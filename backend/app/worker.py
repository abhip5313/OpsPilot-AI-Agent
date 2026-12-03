"""Run the event worker:  python -m app.worker"""

import logging
import signal
import sys
from types import FrameType

from redis import Redis

from app.core.config import get_settings
from app.events.worker import EventWorker


def main() -> int:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(name)s | %(message)s")
    log = logging.getLogger("opspilot.worker")

    client = Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=5)
    client.ping()  # fail fast if Redis is not running

    stopping = False

    def request_stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    worker = EventWorker(
        client,
        max_attempts=settings.event_max_attempts,
        retry_base_seconds=settings.event_retry_base_seconds,
    )
    log.info("Worker started. Press Ctrl+C to stop.")
    worker.run_forever(should_stop=lambda: stopping)
    log.info("Worker stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())