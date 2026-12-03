"""Kubernetes events stored in Loki (written there by Grafana Alloy).

The selector is a fixed template: only the event-handler job and one namespace.
Alloy does not label events with application or pod, so those two are applied
as validated text filters on the line (the pod or deployment name is part of it).
"""

import re

from app.core.redact import sanitize_log_line
from app.integrations.loki_logs import (
    _escape,
    APPLICATION_PATTERN,
    MAX_CONTAINS_CHARS,
    MAX_LIMIT,
    MAX_SINCE_SECONDS,
    NAMESPACE_PATTERN,
    POD_PATTERN,
)
from app.integrations.loki_models import EventLogEntry, EventSearchResult, LogEntry
from app.integrations.loki_reader import LokiReader

EVENTS_JOB = "integrations/kubernetes/eventhandler"
MAX_MESSAGE_CHARS = 300

_NAMESPACE = re.compile(NAMESPACE_PATTERN)
_APPLICATION = re.compile(APPLICATION_PATTERN)
_POD = re.compile(POD_PATTERN)
_FIELD = re.compile(r'([A-Za-z][A-Za-z0-9_]*)=("(?:[^"\\]|\\.)*"|\S*)')


def build_events_logql(
    namespace: str,
    application: str | None = None,
    pod: str | None = None,
    contains: str | None = None,
    warnings_only: bool = False,
) -> str:
    """Build the LogQL for Kubernetes events of one namespace.

    Raises:
        ValueError: any part is invalid.
    """
    if not _NAMESPACE.fullmatch(namespace):
        raise ValueError("invalid namespace")
    query = f'{{job="{EVENTS_JOB}",namespace="{namespace}"}}'

    if application is not None:
        if not _APPLICATION.fullmatch(application):
            raise ValueError("invalid application")
        query += f' |= "{application}"'
    if pod is not None:
        if not _POD.fullmatch(pod):
            raise ValueError("invalid pod")
        query += f' |= "{pod}"'
    if warnings_only:
        query += ' |= "type=Warning"'
    if contains is not None:
        if not 1 <= len(contains) <= MAX_CONTAINS_CHARS:
            raise ValueError("invalid text filter length")
        if any(ord(char) < 32 or ord(char) == 127 for char in contains):
            raise ValueError("text filter must not contain control characters")
        query += f' |= "{_escape(contains)}"'
    return query


def _unquote(value: str) -> str:
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    return re.sub(r"\\(.)", r"\1", value)


def parse_event(entry: LogEntry) -> EventLogEntry:
    """Turn one logfmt event line into a structured event. Unknown lines keep the raw text."""
    fields = {match.group(1): _unquote(match.group(2)) for match in _FIELD.finditer(entry.line)}
    count_text = fields.get("count", "")
    message = fields.get("msg")
    if message is None:
        message = entry.line
    return EventLogEntry(
        timestamp=entry.timestamp,
        namespace=entry.namespace,
        object_name=fields.get("name") or None,
        kind=fields.get("kind") or None,
        reason=fields.get("reason") or None,
        event_type=fields.get("type") or None,
        count=int(count_text) if count_text.isdigit() else None,
        message=sanitize_log_line(message)[:MAX_MESSAGE_CHARS],
    )


def search_events(
    reader: LokiReader,
    namespace: str,
    application: str | None = None,
    pod: str | None = None,
    contains: str | None = None,
    warnings_only: bool = False,
    since_seconds: int = 3600,
    limit: int = 100,
) -> EventSearchResult:
    """Search Kubernetes events of one namespace and return them oldest first.

    Raises:
        ValueError: invalid input (including limit or time range out of bounds).
        LokiUnavailableError / LokiQueryError: Loki problems (see core.exceptions).
    """
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError("limit out of range")
    if not 60 <= since_seconds <= MAX_SINCE_SECONDS:
        raise ValueError("time range out of range")
    logql = build_events_logql(namespace, application, pod, contains, warnings_only)
    raw = reader.query_logs(logql, limit=limit, since_seconds=since_seconds)
    events = [parse_event(item) for item in raw]
    return EventSearchResult(
        query=logql,
        since_seconds=since_seconds,
        limit=limit,
        count=len(events),
        warning_count=sum(1 for item in events if item.event_type == "Warning"),
        entries=events,
    )