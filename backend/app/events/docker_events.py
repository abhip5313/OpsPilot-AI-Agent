"""Convert Docker engine events into normalized OpsPilot events."""

from datetime import datetime, timezone
from typing import Any

from pydantic import TypeAdapter, ValidationError

from app.events.identification import identify_application_by_id
from app.registry.store import RegistryStore
from app.events.models import EventSource, OpsEvent, Severity
from app.integrations.docker_reader import APPLICATION_LABEL
from app.tools.read_only import ApplicationId

MAX_TEXT = 200
MAX_NAME = 100
_APPLICATION_ID = TypeAdapter(ApplicationId)


def _clip(value: Any, limit: int = MAX_TEXT) -> str:
    """Convert to text and cut to a safe length (Docker metadata is untrusted)."""
    return str(value or "")[:limit]


def _to_int(value: Any) -> int | None:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _iso_time(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _application_id(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return _APPLICATION_ID.validate_python(value)
    except ValidationError:
        return None


def _classify(action: str, attributes: dict[str, Any]) -> tuple[str, Severity, int | None] | None:
    """Map a Docker action to (event_type, severity, exit_code). None = not interesting."""
    if action == "start":
        return "docker.container_started", "info", None
    if action == "restart":
        return "docker.container_restarted", "warning", None
    if action == "oom":
        return "docker.container_oom", "error", None
    if action == "die":
        exit_code = _to_int(attributes.get("exitCode"))
        return "docker.container_died", ("info" if exit_code == 0 else "error"), exit_code
    if action.startswith("health_status"):
        status = action.partition(":")[2].strip()
        if status == "unhealthy":
            return "docker.container_unhealthy", "error", None
        if status == "healthy":
            return "docker.container_healthy", "info", None
    return None


def docker_event_to_ops_event(raw: dict[str, Any], registry: RegistryStore | None = None) -> OpsEvent | None:
    """Build an OpsEvent from one raw Docker event, or None if it should be ignored.

    Ignored: other event types, uninteresting actions, containers without a valid
    opspilot.application label, and applications that are not registered.
    """
    event_kind = raw.get("Type")
    if event_kind is not None and event_kind != "container":
        return None

    action = raw.get("Action") or raw.get("status")
    if not isinstance(action, str):
        return None

    actor = raw.get("Actor")
    if not isinstance(actor, dict):
        return None
    attributes = actor.get("Attributes")
    if not isinstance(attributes, dict):
        return None

    application_id = _application_id(attributes.get(APPLICATION_LABEL))
    if application_id is None:
        return None
    application = identify_application_by_id(application_id, registry)
    if application is None:
        return None

    classified = _classify(action, attributes)
    if classified is None:
        return None
    event_type, severity, exit_code = classified

    container_id = _clip(actor.get("ID") or raw.get("id"), 64)[:12]
    unique_time = raw.get("timeNano") or raw.get("time")
    data: dict[str, Any] = {
        "container": _clip(attributes.get("name"), MAX_NAME),
        "container_id": container_id,
        "image": _clip(attributes.get("image")),
        "action": _clip(action, 50),
        "exit_code": exit_code,
        "occurred_at": _iso_time(raw.get("time")),
    }
    try:
        return OpsEvent(
            source=EventSource.DOCKER,
            event_type=event_type,
            application_id=application.application_id,
            environment=application.environment,
            severity_hint=severity,
            dedup_key=f"docker:{container_id}:{event_type}:{unique_time}",
            data=data,
        )
    except ValidationError:
        return None