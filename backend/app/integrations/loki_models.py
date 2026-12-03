"""Data models returned by the Loki integration."""

from pydantic import BaseModel


class LogEntry(BaseModel):
    """One log line with the labels Loki knows about it."""

    timestamp: str  # ISO 8601, UTC
    namespace: str | None = None
    pod: str | None = None
    container: str | None = None
    application: str | None = None
    line: str  # redacted and cut to a safe length


class LogSearchResult(BaseModel):
    """Result of a log search. entries are sorted oldest first.

    query is the LogQL that was run, so the evidence can be reproduced and audited.
    """

    query: str
    since_seconds: int
    limit: int
    count: int
    entries: list[LogEntry]


class EventLogEntry(BaseModel):
    """One Kubernetes event as stored in Loki (parsed from the logfmt line)."""

    timestamp: str  # ISO 8601, UTC
    namespace: str | None = None
    object_name: str | None = None  # name of the pod / deployment the event is about
    kind: str | None = None  # Pod, Deployment, ReplicaSet, ...
    reason: str | None = None  # BackOff, Pulling, Killing, ...
    event_type: str | None = None  # Normal or Warning
    count: int | None = None  # how often Kubernetes saw this event
    message: str  # redacted and cut to a safe length


class EventSearchResult(BaseModel):
    """Result of a Kubernetes event search. entries are sorted oldest first."""

    query: str
    since_seconds: int
    limit: int
    count: int
    warning_count: int
    entries: list[EventLogEntry]