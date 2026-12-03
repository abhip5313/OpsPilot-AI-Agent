"""Unit tests for KubernetesSdkReader using fake Kubernetes client objects."""

from datetime import datetime, timezone
from types import SimpleNamespace as ns
from typing import Any

import pytest
from kubernetes.client.exceptions import ApiException
from kubernetes.config import ConfigException

from app.core.exceptions import (
    KubernetesForbiddenError,
    KubernetesNotFoundError,
    KubernetesRequestError,
    KubernetesUnavailableError,
)
from app.integrations.docker_reader import MAX_LOG_TAIL
from app.integrations.k8s_reader import KubernetesSdkReader

T1 = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
T2 = datetime(2026, 12, 2, 10, 5, tzinfo=timezone.utc)
T3 = datetime(2026, 12, 2, 10, 10, tzinfo=timezone.utc)


def make_status(
    *,
    name: str = "api",
    ready: bool = False,
    restarts: int = 0,
    running: bool = False,
    waiting: tuple[str, str] | None = None,
    terminated: tuple[str, str] | None = None,
    last_terminated: tuple[str, int] | None = None,
) -> Any:
    state = ns(
        running=ns(started_at=T1) if running else None,
        waiting=ns(reason=waiting[0], message=waiting[1]) if waiting else None,
        terminated=ns(reason=terminated[0], message=terminated[1], exit_code=1) if terminated else None,
    )
    last_state = ns(
        terminated=ns(reason=last_terminated[0], exit_code=last_terminated[1], finished_at=T2)
        if last_terminated
        else None
    )
    return ns(name=name, ready=ready, restart_count=restarts, state=state, last_state=last_state)


def make_pod(
    name: str,
    *,
    namespace: str = "demo",
    labels: dict[str, str] | None = None,
    phase: str = "Running",
    statuses: list[Any] | None = None,
) -> Any:
    return ns(
        metadata=ns(name=name, namespace=namespace, labels=labels or {}, creation_timestamp=T1),
        spec=ns(node_name="local-control-plane"),
        status=ns(phase=phase, reason=None, container_statuses=statuses),
    )


def make_event(message: str, when: datetime, name: str = "demo-api-1") -> Any:
    return ns(
        type="Warning",
        reason="BackOff",
        message=message,
        count=5,
        first_timestamp=T1,
        last_timestamp=when,
        event_time=None,
        metadata=ns(creation_timestamp=T1),
        involved_object=ns(kind="Pod", name=name),
    )


class FakeCore:
    """Mimics the parts of kubernetes.client.CoreV1Api we use."""

    def __init__(
        self,
        pods: list[Any] | None = None,
        namespaces: list[Any] | None = None,
        events: list[Any] | None = None,
        log_text: str = "",
        error: Exception | None = None,
    ) -> None:
        self.pods = pods or []
        self.namespaces = namespaces or []
        self.events = events or []
        self.log_text = log_text
        self.error = error
        self.calls: dict[str, Any] = {}

    def _fail(self) -> None:
        if self.error is not None:
            raise self.error

    def list_namespace(self, **kwargs: Any) -> Any:
        self._fail()
        return ns(items=self.namespaces)

    def list_pod_for_all_namespaces(self, label_selector: str | None = None, **kwargs: Any) -> Any:
        self._fail()
        self.calls.update(used="all", selector=label_selector)
        return ns(items=self.pods)

    def list_namespaced_pod(self, namespace: str, label_selector: str | None = None, **kwargs: Any) -> Any:
        self._fail()
        self.calls.update(used="namespaced", selector=label_selector)
        return ns(items=[p for p in self.pods if p.metadata.namespace == namespace])

    def read_namespaced_pod(self, name: str, namespace: str, **kwargs: Any) -> Any:
        self._fail()
        for pod in self.pods:
            if pod.metadata.name == name and pod.metadata.namespace == namespace:
                return pod
        raise ApiException(status=404, reason="Not Found")

    def read_namespaced_pod_log(self, name: str, namespace: str, **kwargs: Any) -> str:
        self._fail()
        self.calls["log_kwargs"] = kwargs
        return self.log_text

    def list_namespaced_event(self, namespace: str, field_selector: str | None = None, **kwargs: Any) -> Any:
        self._fail()
        self.calls["field_selector"] = field_selector
        return ns(items=self.events)


class FakeApps:
    def __init__(self, deployments: list[Any] | None = None) -> None:
        self.deployments = deployments or []

    def list_namespaced_deployment(self, namespace: str, **kwargs: Any) -> Any:
        return ns(items=self.deployments)

    def list_deployment_for_all_namespaces(self, **kwargs: Any) -> Any:
        return ns(items=self.deployments)


def reader_for(core: FakeCore, apps: FakeApps | None = None) -> KubernetesSdkReader:
    return KubernetesSdkReader(api_factory=lambda: (core, apps or FakeApps()))


def test_crashloop_pod_shows_oom_details() -> None:
    status = make_status(
        restarts=4,
        waiting=("CrashLoopBackOff", "back-off 2m40s restarting failed container"),
        last_terminated=("OOMKilled", 137),
    )
    pod = make_pod("demo-api-1", labels={"opspilot.application": "demo-api"}, statuses=[status])
    info = reader_for(FakeCore(pods=[pod])).get_pod("demo", "demo-api-1")

    assert info.status_summary == "CrashLoopBackOff"
    assert info.ready is False
    assert info.restart_count == 4
    assert info.application_id == "demo-api"
    assert info.node == "local-control-plane"
    container = info.containers[0]
    assert container.state == "waiting"
    assert container.last_termination_reason == "OOMKilled"
    assert container.last_exit_code == 137
    assert container.last_terminated_at is not None and container.last_terminated_at.startswith("2026-12-02")


def test_healthy_pod() -> None:
    pod = make_pod("demo-web-1", statuses=[make_status(name="web", ready=True, running=True)])
    info = reader_for(FakeCore(pods=[pod])).get_pod("demo", "demo-web-1")
    assert info.status_summary == "Running"
    assert info.ready is True
    assert info.restart_count == 0
    assert info.application_id is None


def test_terminated_state_reason_is_summary() -> None:
    pod = make_pod("demo-api-1", statuses=[make_status(terminated=("OOMKilled", ""))])
    assert reader_for(FakeCore(pods=[pod])).get_pod("demo", "demo-api-1").status_summary == "OOMKilled"


def test_image_pull_error_and_message_redaction() -> None:
    status = make_status(waiting=("ImagePullBackOff", "pull failed token=abc123 for image x"))
    pod = make_pod("demo-api-1", statuses=[status])
    info = reader_for(FakeCore(pods=[pod])).get_pod("demo", "demo-api-1")
    assert info.status_summary == "ImagePullBackOff"
    message = info.containers[0].message
    assert message is not None
    assert "abc123" not in message


def test_pending_pod_without_container_statuses() -> None:
    pod = make_pod("demo-api-1", phase="Pending", statuses=None)
    info = reader_for(FakeCore(pods=[pod])).get_pod("demo", "demo-api-1")
    assert info.status_summary == "Pending"
    assert info.containers == []
    assert info.ready is False


def test_application_filter_builds_label_selector() -> None:
    core = FakeCore(pods=[make_pod("demo-api-1")])
    reader = reader_for(core)

    reader.list_pods(application_id="demo-api")
    assert core.calls["selector"] == "opspilot.application=demo-api"
    assert core.calls["used"] == "all"

    reader.list_pods(namespace="demo", application_id="demo-api")
    assert core.calls["used"] == "namespaced"


def test_invalid_application_id_is_rejected() -> None:
    reader = reader_for(FakeCore())
    with pytest.raises(KubernetesRequestError):
        reader.list_pods(application_id="Bad_ID,env=prod")


def test_missing_pod_raises_not_found() -> None:
    with pytest.raises(KubernetesNotFoundError):
        reader_for(FakeCore()).get_pod("demo", "nope")


def test_logs_are_redacted_and_tail_capped() -> None:
    core = FakeCore(log_text="2026 INFO ok\n2026 INFO password=hunter2\n")
    logs = reader_for(core).get_pod_logs("demo", "demo-api-1", tail=99999, previous=True, container="api")

    assert logs.tail == MAX_LOG_TAIL
    assert len(logs.lines) == 2
    assert "hunter2" not in " ".join(logs.lines)
    kwargs = core.calls["log_kwargs"]
    assert kwargs["tail_lines"] == MAX_LOG_TAIL
    assert kwargs["previous"] is True
    assert kwargs["container"] == "api"
    assert kwargs["timestamps"] is True


def test_events_newest_first_limited_and_redacted() -> None:
    core = FakeCore(
        events=[
            make_event("first", T1),
            make_event("newest password=hunter2", T3),
            make_event("middle", T2),
        ]
    )
    events = reader_for(core).list_events("demo", object_name="demo-api-1", limit=2)

    assert [e.last_seen for e in events] == [T3.isoformat(), T2.isoformat()]
    assert "hunter2" not in events[0].message
    assert core.calls["field_selector"] == "involvedObject.name=demo-api-1"
    assert events[0].object_name == "demo-api-1"
    assert events[0].count == 5


def test_deployment_health() -> None:
    deployment = ns(
        metadata=ns(name="demo-api", namespace="demo", labels={"opspilot.application": "demo-api"}),
        spec=ns(replicas=1),
        status=ns(
            ready_replicas=None,
            updated_replicas=1,
            available_replicas=None,
            unavailable_replicas=1,
            conditions=[ns(type="Available", status="False")],
        ),
    )
    result = reader_for(FakeCore(), FakeApps([deployment])).list_deployments("demo")

    assert len(result) == 1
    assert result[0].desired_replicas == 1
    assert result[0].ready_replicas == 0
    assert result[0].unavailable_replicas == 1
    assert result[0].healthy is False
    assert result[0].conditions == ["Available=False"]
    assert result[0].application_id == "demo-api"


def test_namespaces() -> None:
    core = FakeCore(
        namespaces=[
            ns(metadata=ns(name="demo"), status=ns(phase="Active")),
            ns(metadata=ns(name="default"), status=ns(phase="Active")),
        ]
    )
    names = [n.name for n in reader_for(core).list_namespaces()]
    assert names == ["default", "demo"]


def test_forbidden_is_translated() -> None:
    core = FakeCore(error=ApiException(status=403, reason="Forbidden"))
    with pytest.raises(KubernetesForbiddenError):
        reader_for(core).list_namespaces()


def test_bad_config_is_unavailable() -> None:
    def boom() -> tuple[Any, Any]:
        raise ConfigException("bad kubeconfig")

    with pytest.raises(KubernetesUnavailableError):
        KubernetesSdkReader(api_factory=boom).list_namespaces()


def test_connection_error_is_unavailable() -> None:
    core = FakeCore(error=OSError("connection refused"))
    with pytest.raises(KubernetesUnavailableError):
        reader_for(core).list_namespaces()