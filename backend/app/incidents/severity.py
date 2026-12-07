"""Severity policy: the starting severity of a problem (detection.py) refined with the environment and repeats.

Plain rules, no I/O, every decision explainable (the reasons are written to the audit log):
- production: one level higher (customers can feel it)
- development: one level lower (nobody depends on it)
- staging: unchanged
- the container restarted REPEAT_THRESHOLD times or more: one level higher (it is not a one-time failure)
The result is never below low and never above critical. While an incident is open it keeps the highest severity
of its events (see the incident store), so the severity of an incident only goes up.
"""

from dataclasses import dataclass

from app.incidents.models import Severity

LEVELS: tuple[Severity, ...] = ("low", "medium", "high", "critical")
REPEAT_THRESHOLD = 10
_MAX_RESTARTS = 10_000_000
_MAX_DIGITS = 8


@dataclass(frozen=True)
class SeverityDecision:
    """The severity of one event and why."""

    severity: Severity
    base: Severity
    reasons: tuple[str, ...]


def _restarts(value: object) -> int | None:
    """A restart count from an event (a number or a text of digits), or None if it cannot be trusted."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdecimal() and len(value.strip()) <= _MAX_DIGITS:
        number = int(value.strip())
    else:
        return None
    return number if 0 <= number <= _MAX_RESTARTS else None


def refine_severity(base: Severity, environment: str, restart_count: object = None) -> SeverityDecision:
    """The severity of a problem in this environment. Never raises."""
    shift = 0
    reasons: list[str] = []
    if environment == "production":
        shift += 1
        reasons.append("production environment: one level higher")
    elif environment == "development":
        shift -= 1
        reasons.append("development environment: one level lower")
    restarts = _restarts(restart_count)
    if restarts is not None and restarts >= REPEAT_THRESHOLD:
        shift += 1
        reasons.append(f"{restarts} restarts: one level higher")
    index = min(max(LEVELS.index(base) + shift, 0), len(LEVELS) - 1)
    return SeverityDecision(LEVELS[index], base, tuple(reasons))