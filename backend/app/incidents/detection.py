"""Decide which events are problems and what kind of problem. Plain rules, no I/O, every decision explainable.

An event that is not a problem (a push, a started container, a successful pipeline) gives None. A problem gets:
- signature_id: the id of the problem. Where the log analysis (Module 3) already knows the problem the same id is
  used (oom_killed, crash_loop, image_pull, missing_config, unhealthy_container, ci_step_failed), so similar-incident
  search and diagnosis work on incidents created from events.
- cause_rank: 3 a cause (out of memory, bad image, bad configuration), 2 a process failure, 1 a bad state,
  0 only a symptom (a crash loop is what you see when something else keeps killing the container).
- severity: a starting value. Module 4 Step 39 refines it with the environment and how often it repeats.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.events.models import OpsEvent
from app.incidents.models import Severity

MAX_FINDING_CHARS = 300
_UNSAFE = re.compile(r"[^\w .:/@=+-]")


@dataclass(frozen=True)
class Classification:
    """What an event means for incident management."""

    signature_id: str
    cause_rank: int
    severity: Severity
    title: str
    finding: str


def _text(value: Any, limit: int = 60) -> str:
    """Make a value from the cluster or from Docker safe for one line of text (no new lines, no odd characters)."""
    if value is None or isinstance(value, bool):
        return "?"
    cleaned = _UNSAFE.sub("?", " ".join(str(value).split()))
    return cleaned[:limit] or "?"


def _title(label: str, event: OpsEvent) -> str:
    return f"{label} in {event.application_id}"[:200]


def _result(
    signature_id: str, cause_rank: int, severity: Severity, title: str, finding: str
) -> Classification:
    return Classification(signature_id, cause_rank, severity, title, finding[:MAX_FINDING_CHARS])


def _k8s_oom(event: OpsEvent, data: dict[str, Any]) -> Classification:
    return _result(
        "oom_killed",
        3,
        "high",
        _title("Out of memory", event),
        f"kubernetes: container {_text(data.get('container'))} in pod {_text(data.get('pod'))} was OOMKilled "
        f"(exit code {_text(data.get('exit_code'))}, {_text(data.get('restart_count'))} restarts)",
    )


def _k8s_crash_loop(event: OpsEvent, data: dict[str, Any]) -> Classification:
    return _result(
        "crash_loop",
        0,
        "high",
        _title("Container crash loop", event),
        f"kubernetes: container {_text(data.get('container'))} in pod {_text(data.get('pod'))} is in "
        f"CrashLoopBackOff after {_text(data.get('restart_count'))} restarts",
    )


def _k8s_image_pull(event: OpsEvent, data: dict[str, Any]) -> Classification:
    return _result(
        "image_pull",
        3,
        "high",
        _title("Image cannot be pulled", event),
        f"kubernetes: pod {_text(data.get('pod'))} cannot pull its image ({_text(data.get('reason'))})",
    )


def _k8s_config_error(event: OpsEvent, data: dict[str, Any]) -> Classification:
    return _result(
        "missing_config",
        3,
        "high",
        _title("Container configuration error", event),
        f"kubernetes: container {_text(data.get('container'))} in pod {_text(data.get('pod'))} has a "
        f"configuration error ({_text(data.get('reason'))})",
    )


def _k8s_pod_failed(event: OpsEvent, data: dict[str, Any]) -> Classification:
    return _result(
        "pod_failed",
        1,
        "high",
        _title("Pod failed", event),
        f"kubernetes: pod {_text(data.get('pod'))} is in state {_text(data.get('reason'))}",
    )


def _docker_oom(event: OpsEvent, data: dict[str, Any]) -> Classification:
    return _result(
        "oom_killed",
        3,
        "high",
        _title("Out of memory", event),
        f"docker: container {_text(data.get('container'))} was killed because it ran out of memory",
    )


def _docker_died(event: OpsEvent, data: dict[str, Any]) -> Classification | None:
    if event.severity_hint != "error":  # exit code 0 is a normal stop
        return None
    return _result(
        "container_died",
        2,
        "medium",
        _title("Container exited with an error", event),
        f"docker: container {_text(data.get('container'))} exited with code {_text(data.get('exit_code'))}",
    )


def _docker_unhealthy(event: OpsEvent, data: dict[str, Any]) -> Classification:
    return _result(
        "unhealthy_container",
        1,
        "medium",
        _title("Container unhealthy", event),
        f"docker: container {_text(data.get('container'))} reports unhealthy (its health check fails)",
    )


def _ci_failed(event: OpsEvent, data: dict[str, Any]) -> Classification | None:
    if event.severity_hint != "error":  # success, cancelled and running pipelines are not incidents
        return None
    return _result(
        "ci_step_failed",
        2,
        "medium",
        f"CI/CD pipeline failed for {event.application_id}"[:200],
        f"github: workflow {_text(data.get('workflow_name'), 100)} {_text(data.get('conclusion'))} on branch "
        f"{_text(data.get('branch'), 100)}",
    )


_RULES: dict[str, Callable[[OpsEvent, dict[str, Any]], Classification | None]] = {
    "k8s.container_oom_killed": _k8s_oom,
    "k8s.crash_loop_back_off": _k8s_crash_loop,
    "k8s.image_pull_failed": _k8s_image_pull,
    "k8s.container_config_error": _k8s_config_error,
    "k8s.pod_failed": _k8s_pod_failed,
    "docker.container_oom": _docker_oom,
    "docker.container_died": _docker_died,
    "docker.container_unhealthy": _docker_unhealthy,
    "github.workflow_run": _ci_failed,
}


def classify_event(event: OpsEvent) -> Classification | None:
    """The problem an event describes, or None if the event is not a problem."""
    rule = _RULES.get(event.event_type)
    if rule is None:
        return None
    return rule(event, event.data)