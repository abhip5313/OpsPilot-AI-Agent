"""A fake Loki reader for tests (no network, no cluster)."""

from typing import Any

from app.integrations.loki_models import LogEntry


def entry(line: str, **overrides: str) -> LogEntry:
    fields: dict[str, str] = {
        "timestamp": "2026-12-03T05:54:26+00:00",
        "namespace": "demo",
        "application": "demo-api",
        "pod": "demo-api-1",
        "container": "api",
    }
    fields.update(overrides)
    return LogEntry(line=line, **fields)


class FakeLoki:
    """Returns the prepared entries and remembers how it was called."""

    def __init__(
        self,
        entries: list[LogEntry] | None = None,
        applications: list[str] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.entries = entries or []
        self.applications = applications or []
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def query_logs(self, logql: str, limit: int, since_seconds: int) -> list[LogEntry]:
        if self.error is not None:
            raise self.error
        self.calls.append({"logql": logql, "limit": limit, "since_seconds": since_seconds})
        return list(self.entries)

    def label_values(self, label: str) -> list[str]:
        if self.error is not None:
            raise self.error
        self.calls.append({"label": label})
        return list(self.applications)