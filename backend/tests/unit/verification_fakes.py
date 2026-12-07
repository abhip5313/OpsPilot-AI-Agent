"""A fake read-only cluster for the tests of the verification (no cluster needed)."""

from app.integrations.k8s_models import ContainerStatusInfo, DeploymentInfo, PodInfo

RESTART = "2026-12-06T10:00:00+00:00"  # the restart time that the fake writer of the executor tests returns
BEFORE = "2026-12-06T09:00:00+00:00"  # an old pod: created long before the restart
AFTER = "2026-12-06T10:00:30+00:00"  # a new pod: created by the rollout


def deployment(
    desired: int = 2, ready: int = 2, updated: int = 2, unavailable: int = 0, name: str = "demo-api"
) -> DeploymentInfo:
    return DeploymentInfo(
        name=name,
        namespace="demo",
        desired_replicas=desired,
        ready_replicas=ready,
        updated_replicas=updated,
        available_replicas=ready,
        unavailable_replicas=unavailable,
        healthy=ready == desired and unavailable == 0,
        conditions=[],
    )


def pod(
    name: str = "demo-api-5d8f7c9b6d-abcde",
    created: str = AFTER,
    status: str = "Running",
    ready: bool = True,
    restarts: int = 0,
    reason: str | None = None,
    last: str | None = None,
) -> PodInfo:
    state = "waiting" if reason else "running"
    container = ContainerStatusInfo(
        name="app",
        ready=ready,
        restart_count=restarts,
        state=state,
        reason=reason,
        last_termination_reason=last,
    )
    return PodInfo(
        name=name,
        namespace="demo",
        phase="Running",
        status_summary=status,
        ready=ready,
        restart_count=restarts,
        created_at=created,
        containers=[container],
    )


HEALTHY = (
    deployment(),
    [pod("demo-api-5d8f7c9b6d-abcde"), pod("demo-api-5d8f7c9b6d-fghij")],
)


class FakeReader:
    """Gives one snapshot (deployment or None, pods) per look. The last snapshot is repeated."""

    def __init__(self, snapshots: list, error: Exception | None = None) -> None:
        self.snapshots = snapshots
        self.error = error
        self.looks = 0

    def _current(self):  # type: ignore[no-untyped-def]
        return self.snapshots[min(self.looks, len(self.snapshots) - 1)]

    def list_deployments(self, namespace: str | None = None) -> list[DeploymentInfo]:
        if self.error is not None:
            raise self.error
        item, _ = self._current()
        return [] if item is None else [item]

    def list_pods(self, namespace: str | None = None, application_id: str | None = None) -> list[PodInfo]:
        _, pods = self._current()
        self.looks += 1
        return list(pods)