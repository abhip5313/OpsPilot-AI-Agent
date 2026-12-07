"""Run the event worker:  python -m app.worker"""

import logging
import signal
import sys
from types import FrameType

from redis import Redis

from app.core.config import get_settings
from app.events.worker import EventWorker
from app.incidents.engine import IncidentEngine, make_incident_handler
from app.alerts.factory import build_alert_service
from app.audit.handler import install_audit_handler
from app.audit.store import SqlAuditStore
from app.incidents.factory import build_incident_analyzer
from app.incidents.store import SqlIncidentStore
from app.registry.store import SqlRegistryStore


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

    registry = SqlRegistryStore(settings.database_url.get_secret_value(), seed_demo=True)
    incidents = SqlIncidentStore(settings.database_url.get_secret_value())
    if settings.audit_db_enabled:
        install_audit_handler(SqlAuditStore(settings.database_url.get_secret_value()))
    analyzer = build_incident_analyzer(settings, incidents, registry)
    engine = IncidentEngine(
        incidents,
        registry,
        window_seconds=settings.incident_window_minutes * 60,
        analyzer=analyzer,
        alerts=build_alert_service(settings),
        severity_policy=settings.severity_policy_enabled,
    )
    worker = EventWorker(
        client,
        handler=make_incident_handler(engine),
        max_attempts=settings.event_max_attempts,
        retry_base_seconds=settings.event_retry_base_seconds,
    )
    log.info("Worker started. Press Ctrl+C to stop.")
    worker.run_forever(should_stop=lambda: stopping)
    log.info("Worker stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())