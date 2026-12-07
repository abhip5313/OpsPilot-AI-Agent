"""Run the event worker:  python -m app.worker"""

import logging
import signal
import sys
from types import FrameType

from redis import Redis

from app.core.config import get_settings
from app.events.pool import EventWorkerPool
from app.events.worker import EventWorker
from app.incidents.background import BackgroundRunner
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
    # Alerts and analyses run here, so a slow cluster or webhook never holds an event thread (Step 43).
    runner = BackgroundRunner(workers=settings.background_workers, max_pending=settings.background_max_pending)
    engine = IncidentEngine(
        incidents,
        registry,
        window_seconds=settings.incident_window_minutes * 60,
        analyzer=analyzer,
        alerts=build_alert_service(settings),
        severity_policy=settings.severity_policy_enabled,
        runner=runner,
    )
    worker = EventWorker(
        client,
        handler=make_incident_handler(engine),
        max_attempts=settings.event_max_attempts,
        retry_base_seconds=settings.event_retry_base_seconds,
    )
    pool = EventWorkerPool(worker, concurrency=settings.worker_concurrency)
    log.info(
        "Worker started with %d event thread(s) and %d background thread(s). Press Ctrl+C to stop.",
        settings.worker_concurrency,
        settings.background_workers,
    )
    threads_stopped = pool.run_until(lambda: stopping)
    jobs_finished = runner.shutdown(settings.worker_shutdown_seconds)
    stats = pool.stats()
    log.info(
        "Worker stopped. events taken=%d, thread errors=%d, background jobs=%s",
        stats.taken,
        stats.errors,
        runner.stats(),
    )
    return 0 if threads_stopped and jobs_finished else 1


if __name__ == "__main__":
    sys.exit(main())