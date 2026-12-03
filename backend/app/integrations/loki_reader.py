"""Read-only access to the Loki HTTP API.

Only two GET calls exist: a range query for log lines and the values of one
label. Nothing writes, deletes or changes Loki. The LogQL text is never taken
from an API caller; it is built by loki_logs.py from validated parts.
"""

import re
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx

from app.core.exceptions import LokiQueryError, LokiUnavailableError
from app.core.redact import sanitize_log_line
from app.integrations.loki_models import LogEntry

MAX_TEXT_CHARS = 300
MAX_LABEL_VALUES = 500
_LABEL_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")


class LokiReader(Protocol):
    """What the rest of OpsPilot may ask of Loki."""

    def query_logs(self, logql: str, limit: int, since_seconds: int) -> list[LogEntry]: ...

    def label_values(self, label: str) -> list[str]: ...


def _clip(value: Any, limit: int = MAX_TEXT_CHARS) -> str:
    """Text that comes from Loki is untrusted: cut it and redact secrets."""
    return sanitize_log_line(str(value))[:limit]


def _timestamp(nanoseconds: int) -> str:
    seconds, nanos = divmod(nanoseconds, 1_000_000_000)
    moment = datetime.fromtimestamp(seconds, tz=timezone.utc).replace(microsecond=nanos // 1000)
    return moment.isoformat()


def _parse_stream(stream: Any) -> list[tuple[int, LogEntry]]:
    """Convert one Loki stream into (nanosecond timestamp, entry) pairs; skip malformed values."""
    if not isinstance(stream, dict):
        return []
    labels = stream.get("stream")
    values = stream.get("values")
    if not isinstance(labels, dict) or not isinstance(values, list):
        return []

    def label(name: str) -> str | None:
        value = labels.get(name)
        return _clip(value, 253) if value else None

    parsed: list[tuple[int, LogEntry]] = []
    for pair in values:
        if not isinstance(pair, list) or len(pair) < 2:
            continue
        try:
            nanoseconds = int(pair[0])
            stamp = _timestamp(nanoseconds)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        entry = LogEntry(
            timestamp=stamp,
            namespace=label("namespace"),
            pod=label("pod"),
            container=label("container"),
            application=label("application"),
            line=sanitize_log_line(str(pair[1]).rstrip("\r\n")),
        )
        parsed.append((nanoseconds, entry))
    return parsed


class LokiHttpReader:
    """Loki reader built on httpx. Connects lazily, so Loki may be down at startup."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        # A ready-made client can be injected (tests use httpx.MockTransport).
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout_seconds)

    def close(self) -> None:
        self._client.close()

    def _get_json(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        try:
            response = self._client.get(path, params=params)
        except httpx.TimeoutException as exc:
            raise LokiUnavailableError("Loki request timed out") from exc
        except httpx.HTTPError as exc:
            raise LokiUnavailableError("Loki cannot be reached") from exc

        if response.status_code == 400:
            # Loki explains a bad query in plain text.
            raise LokiQueryError(_clip(response.text) or "Loki rejected the query")
        if response.status_code >= 400:
            raise LokiUnavailableError(f"Loki answered HTTP {response.status_code}")
        try:
            body: Any = response.json()
        except ValueError as exc:
            raise LokiUnavailableError("Loki returned an unexpected response") from exc
        if not isinstance(body, dict) or body.get("status") != "success":
            raise LokiQueryError("Loki returned an unexpected answer")
        return body

    def query_logs(self, logql: str, limit: int, since_seconds: int) -> list[LogEntry]:
        """Return the newest `limit` matching lines of the last `since_seconds`, oldest first."""
        body = self._get_json(
            "/loki/api/v1/query_range",
            {
                "query": logql,
                "limit": str(limit),
                "since": f"{since_seconds}s",
                "direction": "backward",
            },
        )
        data = body.get("data")
        if not isinstance(data, dict) or data.get("resultType") != "streams":
            raise LokiQueryError("Loki did not return log streams")
        result = data.get("result")
        if not isinstance(result, list):
            raise LokiQueryError("Loki returned no result list")
        pairs: list[tuple[int, LogEntry]] = []
        for stream in result:
            pairs.extend(_parse_stream(stream))
        pairs.sort(key=lambda pair: pair[0])
        return [entry for _, entry in pairs[-limit:]]

    def label_values(self, label: str) -> list[str]:
        """Return the known values of one label (for example application)."""
        if not _LABEL_NAME.fullmatch(label):
            raise ValueError("invalid label name")
        body = self._get_json(f"/loki/api/v1/label/{label}/values", {})
        data = body.get("data")
        if not isinstance(data, list):
            raise LokiQueryError("Loki returned an unexpected label list")
        return sorted({_clip(value, 253) for value in data if isinstance(value, str)})[:MAX_LABEL_VALUES]