"""Convert Kubernetes pod state into normalized OpsPilot events."""

from typing import Any

from pydantic import ValidationError

from app.events.identification import identify_application_by_id
from app.registry.store import RegistryStore
from app.events.models import EventSource, OpsEvent
from app.integrations.k8s_models import ContainerStatusInfo, PodInfo

IMAGE_PULL_REASONS = frozenset({"ImagePullBackOff", "ErrImagePull", "InvalidImageName"})
CONFIG_ERROR_REASONS = frozenset({"CreateContainerConfigError", "CreateContainerError"})
MAX_CONTAINER_NAME = 63  # Kubernetes limit, also keeps dedup keys short
MAX_POD_NAME = 253
MAX_NAMESPACE = 63


def pod_info_to_events(
    pod: PodInfo,
    pod_uid: str,
    registry: RegistryStore | None = None,
    cluster_id: str | None = None,
) -> list[OpsEvent]:
    """Return the failure events that describe the current state of a pod.

    Pods without a valid opspilot.application label, or of applications that are
    not registered, produce nothing. A healthy pod produces nothing.

    One crash can produce two events: k8s.container_oom_killed (the root cause)
    and k8s.crash_loop_back_off (the symptom). Module 4 correlates them.
    """
    if pod.application_id is None:
        return []
    application = identify_application_by_id(pod.application_id, registry, cluster_id)
    if application is None:
        return []

    events: list[OpsEvent] = []

    def add(
        event_type: str,
        container: ContainerStatusInfo | None,
        discriminator: Any,
        reason: str | None,
    ) -> None:
        container_name = container.name[:MAX_CONTAINER_NAME] if container else ""
        data: dict[str, Any] = {
            "namespace": pod.namespace[:MAX_NAMESPACE],
            "pod": pod.name[:MAX_POD_NAME],
            "container": container_name,
            "reason": reason,
            "restart_count": container.restart_count if container else pod.restart_count,
            "last_termination_reason": container.last_termination_reason if container else None,
            "exit_code": container.last_exit_code if container else None,
            "message": container.message if container else None,
            "occurred_at": container.last_terminated_at if container else None,
        }
        try:
            events.append(
                OpsEvent(
                    source=EventSource.KUBERNETES,
                    event_type=event_type,
                    application_id=application.application_id,
                    environment=application.environment,
                    severity_hint="error",
                    dedup_key=f"k8s:{pod_uid[:36]}:{container_name}:{event_type}:{discriminator}",
                    data=data,
                )
            )
        except ValidationError:
            return

    for container in pod.containers:
        if container.state == "waiting":
            if container.reason == "CrashLoopBackOff":
                add("k8s.crash_loop_back_off", container, container.restart_count, container.reason)
            elif container.reason in IMAGE_PULL_REASONS:
                add("k8s.image_pull_failed", container, container.reason, container.reason)
            elif container.reason in CONFIG_ERROR_REASONS:
                add("k8s.container_config_error", container, container.reason, container.reason)
        if container.last_termination_reason == "OOMKilled":
            when = container.last_terminated_at or f"restarts-{container.restart_count}"
            add("k8s.container_oom_killed", container, when, "OOMKilled")

    if pod.phase == "Failed" or pod.status_summary == "Evicted":
        add("k8s.pod_failed", None, f"{pod.phase}-{pod.status_summary}", pod.status_summary)

    return events