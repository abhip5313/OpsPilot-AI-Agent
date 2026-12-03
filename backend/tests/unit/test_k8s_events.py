"""Unit tests for converting pod state into OpsEvents."""

from app.events.k8s_events import pod_info_to_events
from app.events.models import EventSource
from app.integrations.k8s_models import ContainerStatusInfo, PodInfo

UID = "6418ed93-a0f0-4eea-b519-4095ea53cf7f"
OOM_TIME = "2026-12-03T04:02:27+00:00"


def make_container(
    *,
    restarts: int = 0,
    state: str = "running",
    reason: str | None = None,
    message: str | None = None,
    last_reason: str | None = None,
    last_exit: int | None = None,
    last_at: str | None = None,
) -> ContainerStatusInfo:
    return ContainerStatusInfo(
        name="api",
        ready=state == "running",
        restart_count=restarts,
        state=state,
        reason=reason,
        message=message,
        last_termination_reason=last_reason,
        last_exit_code=last_exit,
        last_terminated_at=last_at,
    )


def make_pod(
    containers: list[ContainerStatusInfo],
    *,
    application_id: str | None = "demo-api",
    phase: str = "Running",
    summary: str = "Running",
) -> PodInfo:
    return PodInfo(
        name="demo-api-1",
        namespace="demo",
        application_id=application_id,
        phase=phase,
        status_summary=summary,
        ready=False,
        restart_count=sum(c.restart_count for c in containers),
        containers=containers,
    )


def test_crash_loop_event() -> None:
    container = make_container(restarts=4, state="waiting", reason="CrashLoopBackOff", message="back-off 2m")
    events = pod_info_to_events(make_pod([container]), UID)

    assert len(events) == 1
    event = events[0]
    assert event.event_type == "k8s.crash_loop_back_off"
    assert event.severity_hint == "error"
    assert event.source == EventSource.KUBERNETES
    assert event.application_id == "demo-api"
    assert event.environment == "staging"
    assert event.data["namespace"] == "demo"
    assert event.data["pod"] == "demo-api-1"
    assert event.data["container"] == "api"
    assert event.data["restart_count"] == 4
    assert UID in event.dedup_key


def test_oom_killed_event() -> None:
    container = make_container(restarts=3, last_reason="OOMKilled", last_exit=137, last_at=OOM_TIME)
    events = pod_info_to_events(make_pod([container]), UID)

    assert [e.event_type for e in events] == ["k8s.container_oom_killed"]
    assert events[0].data["exit_code"] == 137
    assert events[0].data["occurred_at"] == OOM_TIME
    assert events[0].dedup_key.endswith(OOM_TIME)


def test_oom_and_crash_loop_give_two_events() -> None:
    container = make_container(
        restarts=4,
        state="waiting",
        reason="CrashLoopBackOff",
        last_reason="OOMKilled",
        last_exit=137,
        last_at=OOM_TIME,
    )
    events = pod_info_to_events(make_pod([container]), UID)
    assert {e.event_type for e in events} == {"k8s.crash_loop_back_off", "k8s.container_oom_killed"}


def test_image_pull_failures() -> None:
    keys = set()
    for reason in ("ErrImagePull", "ImagePullBackOff"):
        container = make_container(state="waiting", reason=reason)
        events = pod_info_to_events(make_pod([container], summary=reason), UID)
        assert [e.event_type for e in events] == ["k8s.image_pull_failed"]
        keys.add(events[0].dedup_key)
    assert len(keys) == 2


def test_container_config_error() -> None:
    container = make_container(state="waiting", reason="CreateContainerConfigError")
    events = pod_info_to_events(make_pod([container]), UID)
    assert [e.event_type for e in events] == ["k8s.container_config_error"]


def test_failed_or_evicted_pod() -> None:
    events = pod_info_to_events(make_pod([], phase="Failed", summary="Evicted"), UID)
    assert [e.event_type for e in events] == ["k8s.pod_failed"]
    assert events[0].data["container"] == ""


def test_healthy_pod_gives_no_events() -> None:
    assert pod_info_to_events(make_pod([make_container()]), UID) == []


def test_pod_without_application_label_is_ignored() -> None:
    container = make_container(state="waiting", reason="CrashLoopBackOff")
    assert pod_info_to_events(make_pod([container], application_id=None), UID) == []


def test_unregistered_application_is_ignored() -> None:
    container = make_container(state="waiting", reason="CrashLoopBackOff")
    assert pod_info_to_events(make_pod([container], application_id="not-registered"), UID) == []


def test_dedup_key_is_stable_and_changes_with_restart_count() -> None:
    def crash(restarts: int) -> PodInfo:
        return make_pod([make_container(restarts=restarts, state="waiting", reason="CrashLoopBackOff")])

    first = pod_info_to_events(crash(4), UID)[0]
    again = pod_info_to_events(crash(4), UID)[0]
    next_restart = pod_info_to_events(crash(5), UID)[0]
    assert first.dedup_key == again.dedup_key
    assert first.dedup_key != next_restart.dedup_key


def test_normal_waiting_reasons_are_ignored() -> None:
    container = make_container(state="waiting", reason="ContainerCreating")
    assert pod_info_to_events(make_pod([container], summary="ContainerCreating"), UID) == []