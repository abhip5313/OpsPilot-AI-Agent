"""The rules that decide whether a rollout restart fixed the problem. Pure functions: no cluster, no database.

The cluster is read, never changed. A pod is "new" if it was created by the rollout (after the restart time).
Old pods are ignored: they are being replaced, and their problems are the reason for the restart.
"""

import re
from datetime import datetime, timedelta, timezone

from app.integrations.k8s_models import DeploymentInfo, PodInfo
from app.verification.models import Observation, PodCheck

# Waiting or terminated reasons that mean "this pod is not going to become healthy by itself".
BAD_STATES = frozenset(
    {
        "CrashLoopBackOff",
        "ImagePullBackOff",
        "ErrImagePull",
        "InvalidImageName",
        "ErrImageNeverPull",
        "CreateContainerConfigError",
        "CreateContainerError",
        "RunContainerError",
        "OOMKilled",
        "Error",
        "Evicted",
        "Failed",
    }
)

# Pod creation times have a precision of one second and the clocks of OpsPilot and the cluster may differ a little.
CLOCK_TOLERANCE = timedelta(seconds=5)


def parse_time(value: str | None) -> datetime | None:
    """An ISO time as an aware UTC datetime, or None if it is missing or not readable."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def pods_of_deployment(pods: list[PodInfo], deployment: str) -> list[PodInfo]:
    """The pods that a Deployment makes: <deployment>-<replicaset hash>-<suffix> (a name with more parts is another app)."""
    pattern = re.compile(rf"^{re.escape(deployment)}-[a-z0-9]{{6,10}}-[a-z0-9]{{5}}$")
    return [pod for pod in pods if pattern.fullmatch(pod.name)]


def _problem(pod: PodInfo) -> str | None:
    """Why a new pod is not healthy, or None."""
    if pod.status_summary in BAD_STATES:
        return pod.status_summary
    for container in pod.containers:
        if container.reason in BAD_STATES:
            return f"{container.name}: {container.reason}"
        if container.last_termination_reason in BAD_STATES:
            return f"{container.name}: last stopped with {container.last_termination_reason}"
    if pod.restart_count > 0:
        return f"restarted {pod.restart_count} time(s) after the rollout"
    return None


def evaluate(deployment: DeploymentInfo | None, pods: list[PodInfo], restarted_at: datetime) -> Observation:
    """Judge one look at the cluster."""
    if deployment is None:
        return Observation(verdict="unknown", message="The Deployment was not found in the cluster.")
    if deployment.desired_replicas == 0:
        return Observation(
            verdict="unknown",
            message="The Deployment is scaled to 0 replicas: there is nothing to verify.",
            desired_replicas=0,
            ready_replicas=deployment.ready_replicas,
            updated_replicas=deployment.updated_replicas,
            unavailable_replicas=deployment.unavailable_replicas,
        )

    border = restarted_at - CLOCK_TOLERANCE
    checks: list[PodCheck] = []
    problems: list[str] = []
    for pod in pods:
        created = parse_time(pod.created_at)
        is_new = created is None or created >= border
        problem = _problem(pod) if is_new else None
        if problem is not None:
            problems.append(f"{pod.name} ({problem})")
        checks.append(
            PodCheck(
                name=pod.name,
                status=pod.status_summary,
                ready=pod.ready,
                restart_count=pod.restart_count,
                new=is_new,
                problem=problem,
            )
        )

    numbers = {
        "desired_replicas": deployment.desired_replicas,
        "ready_replicas": deployment.ready_replicas,
        "updated_replicas": deployment.updated_replicas,
        "unavailable_replicas": deployment.unavailable_replicas,
        "pods": checks,
    }
    if problems:
        return Observation(
            verdict="not_resolved",
            message=f"A new pod has a problem after the restart: {'; '.join(problems[:3])}.",
            **numbers,
        )
    complete = (
        deployment.ready_replicas >= deployment.desired_replicas
        and deployment.updated_replicas >= deployment.desired_replicas
        and deployment.unavailable_replicas == 0
    )
    if complete:
        return Observation(
            verdict="resolved",
            message=(
                f"The rollout is complete: {deployment.ready_replicas} of {deployment.desired_replicas} pods are ready "
                "and none of the new pods has a problem."
            ),
            **numbers,
        )
    return Observation(
        verdict="pending",
        message=(
            f"The rollout is not finished: {deployment.ready_replicas} of {deployment.desired_replicas} pods are ready, "
            f"{deployment.updated_replicas} updated."
        ),
        **numbers,
    )