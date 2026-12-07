"""Convert GitHub webhook payloads into normalized OpsPilot events."""

from typing import Any

from pydantic import ValidationError

from app.core.exceptions import OpsPilotError
from app.events.identification import identify_application_by_repository
from app.registry.store import RegistryStore
from app.events.models import EventSource, OpsEvent, Severity

SUPPORTED_EVENTS: frozenset[str] = frozenset({"push", "pull_request", "workflow_run"})
FAILED_CONCLUSIONS: frozenset[str] = frozenset({"failure", "timed_out", "startup_failure"})
MAX_TEXT = 200


class UnsupportedEventError(OpsPilotError):
    """The GitHub event type is not one we process."""


class UnknownApplicationError(OpsPilotError):
    """No registered application matches the repository."""


class InvalidPayloadError(OpsPilotError):
    """The payload is missing required fields or is malformed."""


def _dig(data: Any, *keys: str) -> Any:
    """Safely read a nested value from dictionaries; returns None if missing."""
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _clip(value: Any, limit: int = MAX_TEXT) -> str:
    """Convert to text and cut to a safe length (payload text is untrusted)."""
    return str(value or "")[:limit]


def _push_data(payload: dict[str, Any]) -> tuple[dict[str, Any], Severity]:
    ref_name = str(payload.get("ref") or "")
    data: dict[str, Any] = {
        "branch": _clip(ref_name.removeprefix("refs/heads/"), 100),
        "commit_id": _clip(_dig(payload, "head_commit", "id") or payload.get("after"), 64),
        "message": _clip(_dig(payload, "head_commit", "message")),
        "pusher": _clip(_dig(payload, "pusher", "name"), 100),
    }
    return data, "info"


def _pull_request_data(payload: dict[str, Any]) -> tuple[dict[str, Any], Severity]:
    data: dict[str, Any] = {
        "action": _clip(payload.get("action"), 50),
        "number": payload.get("number") if isinstance(payload.get("number"), int) else None,
        "title": _clip(_dig(payload, "pull_request", "title")),
        "author": _clip(_dig(payload, "pull_request", "user", "login"), 100),
        "source_branch": _clip(_dig(payload, "pull_request", "head", "ref"), 100),
        "target_branch": _clip(_dig(payload, "pull_request", "base", "ref"), 100),
        "merged": bool(_dig(payload, "pull_request", "merged")),
        "url": _clip(_dig(payload, "pull_request", "html_url"), 300),
    }
    return data, "info"


def _workflow_run_data(payload: dict[str, Any]) -> tuple[dict[str, Any], Severity]:
    action = _clip(payload.get("action"), 50)
    conclusion = _clip(_dig(payload, "workflow_run", "conclusion"), 50)
    data: dict[str, Any] = {
        "action": action,
        "workflow_name": _clip(_dig(payload, "workflow_run", "name"), 100),
        "run_id": _dig(payload, "workflow_run", "id") if isinstance(_dig(payload, "workflow_run", "id"), int) else None,
        "conclusion": conclusion,
        "branch": _clip(_dig(payload, "workflow_run", "head_branch"), 100),
        "commit_id": _clip(_dig(payload, "workflow_run", "head_sha"), 64),
        "url": _clip(_dig(payload, "workflow_run", "html_url"), 300),
    }
    severity: Severity = "info"
    if action == "completed" and conclusion in FAILED_CONCLUSIONS:
        severity = "error"
    elif action == "completed" and conclusion == "cancelled":
        severity = "warning"
    return data, severity


def parse_github_event(
    event_name: str,
    delivery_id: str,
    payload: dict[str, Any],
    registry: RegistryStore | None = None,
) -> OpsEvent:
    """Build a normalized OpsEvent from a GitHub webhook.

    Raises:
        UnsupportedEventError: event type is not supported.
        InvalidPayloadError: payload is malformed.
        UnknownApplicationError: repository is not registered.
    """
    if event_name not in SUPPORTED_EVENTS:
        raise UnsupportedEventError(event_name)

    repository = _dig(payload, "repository", "full_name")
    if not isinstance(repository, str) or not repository:
        raise InvalidPayloadError("payload has no repository.full_name")

    application = identify_application_by_repository(repository, registry)
    if application is None:
        raise UnknownApplicationError(repository)

    if event_name == "push":
        data, severity = _push_data(payload)
    elif event_name == "pull_request":
        data, severity = _pull_request_data(payload)
    else:
        data, severity = _workflow_run_data(payload)
    data["repository"] = repository

    try:
        return OpsEvent(
            source=EventSource.GITHUB,
            event_type=f"github.{event_name}",
            application_id=application.application_id,
            environment=application.environment,
            severity_hint=severity,
            dedup_key=f"github:{delivery_id}",
            data=data,
        )
    except ValidationError as exc:
        raise InvalidPayloadError(f"event failed validation: {exc.error_count()} error(s)") from exc
