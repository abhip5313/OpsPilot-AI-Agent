"""Collect logs, events, metrics and pod status of one application into one bundle.

Every source is read-only and fails on its own: if Prometheus is down the bundle
still carries the logs and events, and says so in warnings. Each source runs in its
own tracing span (a no-op unless OTEL_ENABLED=true).
"""

import re
from datetime import datetime, timezone

from app.core.exceptions import KubernetesError, LokiError, PrometheusError
from app.core.telemetry import mark_failed, traced
from app.evidence.models import EvidenceBundle
from app.integrations.k8s_models import PodInfo
from app.integrations.k8s_reader import K8sReader
from app.integrations.loki_events import search_events
from app.integrations.loki_logs import (
    APPLICATION_PATTERN,
    MAX_SINCE_SECONDS,
    NAMESPACE_PATTERN,
    search_logs,
)
from app.integrations.loki_models import EventLogEntry, EventSearchResult, LogSearchResult
from app.integrations.loki_reader import LokiReader
from app.integrations.prometheus_models import MetricSnapshot
from app.integrations.prometheus_reader import PrometheusReader
from app.integrations.prometheus_snapshot import build_metric_snapshot

MAX_EVENT_FINDINGS = 5
FINDING_MESSAGE_CHARS = 120

_NAMESPACE = re.compile(NAMESPACE_PATTERN)
_APPLICATION = re.compile(APPLICATION_PATTERN)
_ERROR_WORDS = re.compile(r"\b(error|fatal|panic|exception|traceback|failed)\b", re.IGNORECASE)


def _belongs_to(name: str, application: str) -> bool:
    """A pod or deployment belongs to the application if it is named like it (name or name-suffix)."""
    return name == application or name.startswith(f"{application}-")


def _filter_metrics(snapshot: MetricSnapshot, application: str) -> MetricSnapshot:
    """Keep only the part of a namespace snapshot that is about one application."""
    return snapshot.model_copy(
        update={
            "containers": [c for c in snapshot.containers if _belongs_to(c.pod, application)],
            "deployments": [d for d in snapshot.deployments if d.name == application],
            "findings": [
                f
                for f in snapshot.findings
                if f.startswith(f"{application}-") or f.startswith(f"deployment {application}:")
            ],
        }
    )


def _pod_findings(pods: list[PodInfo]) -> list[str]:
    out: list[str] = []
    for pod in pods:
        if not pod.ready:
            out.append(f"kubernetes: pod {pod.name} is {pod.status_summary} ({pod.restart_count} restarts)")
        for container in pod.containers:
            if container.last_termination_reason:
                code = f", exit code {container.last_exit_code}" if container.last_exit_code is not None else ""
                out.append(
                    f"kubernetes: {pod.name}/{container.name} last terminated: "
                    f"{container.last_termination_reason}{code}"
                )
    return out


def _event_findings(events: EventSearchResult) -> list[str]:
    """One sentence per (object, reason) Warning, the most frequent first."""
    groups: dict[tuple[str, str], EventLogEntry] = {}
    for event in events.entries:
        if event.event_type != "Warning" or not event.reason:
            continue
        key = (event.object_name or "unknown", event.reason)
        known = groups.get(key)
        if known is None or (event.count or 0) >= (known.count or 0):
            groups[key] = event
    top = sorted(groups.values(), key=lambda e: e.count or 0, reverse=True)[:MAX_EVENT_FINDINGS]
    return [
        f"events: {e.reason} on {e.object_name or 'unknown'} seen {e.count or 1} times: "
        f"{e.message[:FINDING_MESSAGE_CHARS]}"
        for e in top
    ]


def _log_findings(logs: LogSearchResult, since_seconds: int) -> list[str]:
    if logs.count == 0:
        return [f"logs: no log lines in the last {since_seconds // 60} minutes"]
    errors = sum(1 for entry in logs.entries if _ERROR_WORDS.search(entry.line))
    if errors:
        return [f"logs: {errors} of {logs.count} lines look like errors"]
    return []


def collect_evidence(
    k8s: K8sReader,
    prometheus: PrometheusReader,
    loki: LokiReader,
    namespace: str,
    application: str,
    since_seconds: int = 1800,
    log_limit: int = 50,
    event_limit: int = 50,
) -> EvidenceBundle:
    """Read all four sources for one application and merge them.

    Raises:
        ValueError: namespace, application or time range is invalid (nothing is read then).
    """
    if not _NAMESPACE.fullmatch(namespace):
        raise ValueError("invalid namespace")
    if not _APPLICATION.fullmatch(application):
        raise ValueError("invalid application")
    if not 60 <= since_seconds <= MAX_SINCE_SECONDS:
        raise ValueError("time range out of range")

    sources: list[str] = []
    warnings: list[str] = []
    findings: list[str] = []
    pods: list[PodInfo] | None = None
    metrics: MetricSnapshot | None = None
    events: EventSearchResult | None = None
    logs: LogSearchResult | None = None

    with traced("evidence.collect", namespace=namespace, application=application) as root:
        with traced("evidence.kubernetes") as span:
            try:
                pods = k8s.list_pods(namespace, application_id=application)
                sources.append("kubernetes")
                findings.extend(_pod_findings(pods))
            except KubernetesError:
                warnings.append("kubernetes: not available")
                mark_failed(span, "not available")

        with traced("evidence.metrics") as span:
            try:
                metrics = _filter_metrics(build_metric_snapshot(prometheus, namespace), application)
                sources.append("metrics")
                findings.extend(f"metrics: {text}" for text in metrics.findings)
                warnings.extend(f"metrics: {text}" for text in metrics.warnings)
            except PrometheusError:
                warnings.append("metrics: not available")
                mark_failed(span, "not available")

        with traced("evidence.events") as span:
            try:
                events = search_events(
                    loki, namespace, application=application, since_seconds=since_seconds, limit=event_limit
                )
                sources.append("events")
                findings.extend(_event_findings(events))
            except LokiError:
                warnings.append("events: not available")
                mark_failed(span, "not available")

        with traced("evidence.logs") as span:
            try:
                logs = search_logs(
                    loki, namespace, application=application, since_seconds=since_seconds, limit=log_limit
                )
                sources.append("logs")
                findings.extend(_log_findings(logs, since_seconds))
            except LokiError:
                warnings.append("logs: not available")
                mark_failed(span, "not available")

        root.set_attribute("evidence.sources", ",".join(sources))
        root.set_attribute("evidence.findings", len(findings))

    return EvidenceBundle(
        namespace=namespace,
        application=application,
        since_seconds=since_seconds,
        collected_at=datetime.now(timezone.utc).isoformat(),
        available_sources=sources,
        pods=pods,
        metrics=metrics,
        events=events,
        logs=logs,
        findings=findings,
        warnings=warnings,
    )