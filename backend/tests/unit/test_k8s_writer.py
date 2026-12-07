"""Unit tests for KubernetesSdkWriter using a fake Kubernetes client."""

from datetime import datetime, timezone
from types import SimpleNamespace as ns
from typing import Any

import pytest
from kubernetes.client.exceptions import ApiException
from kubernetes.config import ConfigException

from app.core.exceptions import (
    ClusterNotConfiguredError,
    KubernetesForbiddenError,
    KubernetesNotFoundError,
    KubernetesRequestError,
    KubernetesUnavailableError,
)
from app.remediation.cluster_writers import ClusterWriters
from app.remediation.k8s_writer import FIELD_MANAGER, RESTART_ANNOTATION, KubernetesSdkWriter

NOW = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)


class FakeApps:
    def __init__(self, error: Exception | None = None, replicas: int | None = 2, paused: bool | None = None) -> None:
        self.error = error
        self.replicas = replicas
        self.paused = paused
        self.reads: list[tuple[Any, ...]] = []
        self.patches: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []

    def read_namespaced_deployment(self, name: str, namespace: str, **kwargs: Any) -> Any:
        self.reads.append((name, namespace, kwargs))
        if self.error is not None:
            raise self.error
        return ns(spec=ns(replicas=self.replicas, paused=self.paused), status=ns(ready_replicas=1))

    def patch_namespaced_deployment(self, name: str, namespace: str, body: dict[str, Any], **kwargs: Any) -> None:
        self.patches.append((name, namespace, body, kwargs))
        if self.error is not None:
            raise self.error


def make_writer(apps: FakeApps) -> KubernetesSdkWriter:
    return KubernetesSdkWriter("unused.yaml", timeout_seconds=7, api_factory=lambda: apps, clock=lambda: NOW)


def test_a_deployment_is_read() -> None:
    apps = FakeApps(replicas=3, paused=True)
    snapshot = make_writer(apps).read_deployment("demo", "demo-api")
    assert (snapshot.name, snapshot.namespace, snapshot.desired_replicas, snapshot.ready_replicas, snapshot.paused) == (
        "demo-api", "demo", 3, 1, True,
    )
    assert apps.reads[0][:2] == ("demo-api", "demo") and apps.reads[0][2]["_request_timeout"] == 7


def test_missing_replicas_mean_one_and_a_missing_paused_flag_means_not_paused() -> None:
    snapshot = make_writer(FakeApps(replicas=None, paused=None)).read_deployment("demo", "demo-api")
    assert snapshot.desired_replicas == 1 and snapshot.paused is False


def test_a_restart_only_sets_the_restart_annotation() -> None:
    apps = FakeApps()
    stamp = make_writer(apps).restart_deployment("demo", "demo-api", dry_run=False)
    assert stamp == NOW.isoformat()
    name, namespace, body, options = apps.patches[0]
    assert (name, namespace) == ("demo-api", "demo")
    assert body == {"spec": {"template": {"metadata": {"annotations": {RESTART_ANNOTATION: NOW.isoformat()}}}}}
    assert options["field_manager"] == FIELD_MANAGER
    assert options["_content_type"] == "application/strategic-merge-patch+json"
    assert options["_request_timeout"] == 7
    assert "dry_run" not in options


def test_a_dry_run_asks_the_cluster_to_change_nothing() -> None:
    apps = FakeApps()
    make_writer(apps).restart_deployment("demo", "demo-api", dry_run=True)
    assert apps.patches[0][3]["dry_run"] == "All"


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (404, KubernetesNotFoundError),
        (403, KubernetesForbiddenError),
        (401, KubernetesForbiddenError),
        (400, KubernetesRequestError),
        (422, KubernetesRequestError),
        (500, KubernetesUnavailableError),
    ],
)
def test_cluster_errors_become_opspilot_errors(status: int, error_type: type[Exception]) -> None:
    writer = make_writer(FakeApps(error=ApiException(status=status)))
    with pytest.raises(error_type):
        writer.read_deployment("demo", "demo-api")
    with pytest.raises(error_type):
        writer.restart_deployment("demo", "demo-api", dry_run=False)


def test_an_unusable_kubeconfig_is_reloaded_next_time() -> None:
    created: list[FakeApps] = []

    def factory() -> FakeApps:
        apps = FakeApps(error=ConfigException("bad kubeconfig") if not created else None)
        created.append(apps)
        return apps

    writer = KubernetesSdkWriter("unused.yaml", api_factory=factory, clock=lambda: NOW)
    with pytest.raises(KubernetesUnavailableError) as caught:
        writer.read_deployment("demo", "demo-api")
    assert "unused.yaml" not in str(caught.value)
    writer._api = None
    assert writer.restart_deployment("demo", "demo-api", dry_run=True) == NOW.isoformat()
    assert len(created) == 2


def test_names_that_are_not_kubernetes_names_never_reach_the_cluster() -> None:
    apps = FakeApps()
    writer = make_writer(apps)
    for namespace, name in (("demo", "Bad_Name"), ("Demo", "demo-api"), ("demo", "a/b"), ("demo", "x; rm -rf /"), ("", "demo-api")):
        with pytest.raises(KubernetesRequestError):
            writer.read_deployment(namespace, name)
        with pytest.raises(KubernetesRequestError):
            writer.restart_deployment(namespace, name, dry_run=False)
    assert apps.reads == [] and apps.patches == []


def test_a_cluster_has_a_writer_only_if_it_is_in_the_executor_list() -> None:
    created: list[str] = []

    def factory(path: str) -> Any:
        created.append(path)
        return object()

    writers = ClusterWriters({"kind-local": "writer.yaml", "blank": "  "}, factory)
    first = writers.for_cluster("kind-local")
    assert writers.for_cluster("kind-local") is first and created == ["writer.yaml"]
    for cluster_id in ("other", "blank", "default"):
        with pytest.raises(ClusterNotConfiguredError):
            writers.for_cluster(cluster_id)