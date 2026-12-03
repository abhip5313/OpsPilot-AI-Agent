"""Safe log search on top of a LokiReader.

The LogQL is assembled here from validated parts only:
- every label value must match a strict pattern (no quotes, braces or operators),
- the optional text filter is escaped and length-limited.
"""

import re

from app.integrations.loki_models import LogSearchResult
from app.integrations.loki_reader import LokiReader

NAMESPACE_PATTERN = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"
APPLICATION_PATTERN = r"^[a-z0-9][a-z0-9-]{0,63}$"
POD_PATTERN = r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$"
CONTAINER_PATTERN = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"

MAX_CONTAINS_CHARS = 100
MAX_LIMIT = 500
MAX_SINCE_SECONDS = 48 * 3600  # matches the 48 hour retention of Loki in kind

_PATTERNS = {
    "namespace": re.compile(NAMESPACE_PATTERN),
    "application": re.compile(APPLICATION_PATTERN),
    "pod": re.compile(POD_PATTERN),
    "container": re.compile(CONTAINER_PATTERN),
}


def _escape(text: str) -> str:
    """Escape text for use inside a double-quoted LogQL string."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def build_logql(
    namespace: str,
    application: str | None = None,
    pod: str | None = None,
    container: str | None = None,
    contains: str | None = None,
) -> str:
    """Build the LogQL query for one namespace, optionally narrowed down.

    Raises:
        ValueError: any part is invalid.
    """
    values = {"namespace": namespace, "application": application, "pod": pod, "container": container}
    matchers: list[str] = []
    for name, value in values.items():
        if value is None:
            continue
        if not _PATTERNS[name].fullmatch(value):
            raise ValueError(f"invalid {name}")
        matchers.append(f'{name}="{value}"')
    query = "{" + ",".join(matchers) + "}"

    if contains is not None:
        if not 1 <= len(contains) <= MAX_CONTAINS_CHARS:
            raise ValueError("invalid text filter length")
        if any(ord(char) < 32 or ord(char) == 127 for char in contains):
            raise ValueError("text filter must not contain control characters")
        query += f' |= "{_escape(contains)}"'
    return query


def search_logs(
    reader: LokiReader,
    namespace: str,
    application: str | None = None,
    pod: str | None = None,
    container: str | None = None,
    contains: str | None = None,
    since_seconds: int = 900,
    limit: int = 100,
) -> LogSearchResult:
    """Search logs of one namespace and return them oldest first.

    Raises:
        ValueError: invalid input (including limit or time range out of bounds).
        LokiUnavailableError / LokiQueryError: Loki problems (see core.exceptions).
    """
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError("limit out of range")
    if not 60 <= since_seconds <= MAX_SINCE_SECONDS:
        raise ValueError("time range out of range")
    logql = build_logql(namespace, application, pod, container, contains)
    entries = reader.query_logs(logql, limit=limit, since_seconds=since_seconds)
    return LogSearchResult(
        query=logql,
        since_seconds=since_seconds,
        limit=limit,
        count=len(entries),
        entries=entries,
    )