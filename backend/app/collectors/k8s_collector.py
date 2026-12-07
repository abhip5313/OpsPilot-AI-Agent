"""Watch pods of registered applications and publish failure events to the event sink.

Run:  python -m app.collectors.k8s_collector
Requires EVENT_BACKEND=redis, KUBE_CONFIG_PATH (the read-only kubeconfig),
a reachable cluster and Redis.
"""

import logging
import signal
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from types import FrameType
from typing import Any

from kubernetes import client, config, watch
from redis import Redis

from app.collectors.streams import stream_with_heartbeat
from app.core.audit import audit_event
from app.core.config import get_settings
from app.events.k8s_events import pod_info_to_events
from app.events.sink import EventSink, RedisEventSink
from app.registry.store import RegistryStore, SqlRegistryStore
from app.integrations.docker_reader import APPLICATION_LABEL
from app.integrations.k8s_reader import to_pod_info

logger = logging.getLogger("opspilot.collector")

# Opens a stream of pod watch events ({"type": "ADDED|MODIFIED|...", "object": pod}).
# The stream may yield None as a heartbeat so the caller can check for shutdown.
PodStreamFactory = Callable[[], Iterable[dict[str, Any] | None]]

WATCH_TIMEOUT_SECONDS = 300


class KubernetesPodCollector:
    """Turns pod state changes into OpsEvents. Reconnects on failure.

    Every new watch starts with a snapshot of the current pods, so nothing is
    missed after a reconnect. Deduplication keeps the snapshot from creating
    duplicate events.
    """

    def __init__(
        self,
        stream_factory: PodStreamFactory,
        sink: EventSink,
        retry_seconds: float = 5.0,
        sleep: Callable[[float], None] = time.sleep,
        registry: RegistryStore | None = None,
        cluster_id: str | None = None,
    ) -> None:
        self._stream_factory = stream_factory
        self._sink = sink
        self._retry_seconds = retry_seconds
        self._sleep = sleep
        self._registry = registry
        self._cluster_id = cluster_id

    def handle(self, item: dict[str, Any]) -> int:
        """Process one watch item. Return how many new events were stored."""
        if item.get("type") not in ("ADDED", "MODIFIED"):
            return 0
        pod = item.get("object")
        if pod is None:
            return 0

        info = to_pod_info(pod)
        uid = str(getattr(getattr(pod, "metadata", None), "uid", "") or "") or f"{info.namespace}.{info.name}"

        stored = 0
        for event in pod_info_to_events(info, uid, self._registry, self._cluster_id):
            if self._sink.publish(event):
                stored += 1
                logger.info("Collected %s for %s (%s)", event.event_type, event.application_id, info.name)
                audit_event(
                    "k8s_event_collected",
                    event_id=event.event_id,
                    event_type=event.event_type,
                    application_id=event.application_id,
                    severity=event.severity_hint,
                )
        return stored

    def consume(self, items: Iterable[dict[str, Any] | None], should_stop: Callable[[], bool]) -> None:
        """Handle watch items until the stream ends or should_stop() becomes True."""
        for item in items:
            if item is not None:
                self.handle(item)
            if should_stop():
                return

    def run_forever(self, should_stop: Callable[[], bool] = lambda: False) -> None:
        """Keep collecting until should_stop() is True; reconnect after any failure."""
        while not should_stop():
            try:
                self.consume(self._stream_factory(), should_stop)
            except Exception as exc:  # noqa: BLE001 - a collector must survive any stream or sink failure
                logger.warning("Kubernetes pod stream failed (%s); retrying", type(exc).__name__)
            if not should_stop():
                self._sleep(self._retry_seconds)


def sdk_pod_stream(
    config_path: str | None,
    context: str | None,
    timeout_seconds: int = WATCH_TIMEOUT_SECONDS,
) -> PodStreamFactory:
    """Real pod watch from the Kubernetes client (blocking read runs in a background thread)."""

    def open_stream() -> Iterable[dict[str, Any] | None]:
        api_client = config.new_client_from_config(config_file=config_path, context=context)
        core = client.CoreV1Api(api_client)

        def watch_pods() -> Iterable[dict[str, Any]]:
            # A label selector without a value means "the label exists".
            yield from watch.Watch().stream(
                core.list_pod_for_all_namespaces,
                label_selector=APPLICATION_LABEL,
                timeout_seconds=timeout_seconds,
                _request_timeout=timeout_seconds + 30,
            )

        return stream_with_heartbeat(watch_pods)

    return open_stream


def main() -> int:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(name)s | %(message)s")

    if settings.event_backend != "redis":
        logger.error("EVENT_BACKEND must be 'redis' for the collector (current: %s)", settings.event_backend)
        return 2
    if not settings.kube_config_path or not Path(settings.kube_config_path).is_file():
        logger.error(
            "KUBE_CONFIG_PATH must point to the read-only kubeconfig. "
            "Create it with scripts\\refresh-k8s-kubeconfig.ps1 and set it in backend\\.env"
        )
        return 2

    redis_client = Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=5)
    redis_client.ping()  # fail fast if Redis is not running
    sink = RedisEventSink(redis_client, dedup_ttl_seconds=settings.event_dedup_ttl_seconds)

    stopping = False

    def request_stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    registry = SqlRegistryStore(settings.database_url.get_secret_value(), seed_demo=True)
    collector = KubernetesPodCollector(
        sdk_pod_stream(settings.kube_config_path, settings.kube_context),
        sink,
        registry=registry,
        cluster_id=settings.collector_cluster_id,
    )
    if settings.collector_cluster_id:
        logger.info("Only applications registered in cluster '%s' are collected", settings.collector_cluster_id)
    logger.info("Kubernetes pod collector started. Press Ctrl+C to stop.")
    collector.run_forever(should_stop=lambda: stopping)
    logger.info("Kubernetes pod collector stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())