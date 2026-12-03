"""Unit tests for the namespace metric snapshot (fake Prometheus)."""

import pytest

from app.core.exceptions import PrometheusQueryError, PrometheusUnavailableError
from app.integrations.prometheus_snapshot import build_metric_snapshot
from tests.prom_fakes import FakePrometheus, oom_scenario, sample


def test_oom_scenario_is_detected() -> None:
    snapshot = build_metric_snapshot(FakePrometheus(data=oom_scenario()), "demo")

    assert snapshot.namespace == "demo"
    assert snapshot.warnings == []
    api, web = snapshot.containers  # sorted by pod name: demo-api-abc, demo-web-xyz
    assert (api.pod, api.container) == ("demo-api-abc", "api")
    assert api.oom_killed is True
    assert api.crash_looping is True
    assert api.restarts == 7
    assert api.memory_mib == 60.0
    assert api.memory_limit_mib == 64.0
    assert api.cpu_cores == 0.02
    assert web.oom_killed is False
    assert web.crash_looping is False
    assert web.memory_mib == 3.0


def test_findings_describe_the_evidence() -> None:
    findings = build_metric_snapshot(FakePrometheus(data=oom_scenario()), "demo").findings
    assert any("demo-api-abc/api" in f and "OOMKilled" in f and "64 MiB" in f for f in findings)
    assert any("CrashLoopBackOff" in f for f in findings)
    assert any("memory at 94% of its 64 MiB limit" in f for f in findings)
    assert any(f == "deployment demo-api: 0/1 replicas available" for f in findings)
    assert not any("demo-web" in f for f in findings)


def test_deployments_are_summarised() -> None:
    deployments = build_metric_snapshot(FakePrometheus(data=oom_scenario()), "demo").deployments
    by_name = {d.name: d for d in deployments}
    assert by_name["demo-api"].healthy is False
    assert by_name["demo-api"].available_replicas == 0
    assert by_name["demo-web"].healthy is True


def test_healthy_namespace_has_no_findings() -> None:
    data = {
        "kube_pod_container_status_restarts_total": [sample(0, namespace="demo", pod="w-1", container="web")],
        "kube_deployment_spec_replicas": [sample(1, namespace="demo", deployment="web")],
        "kube_deployment_status_replicas_available": [sample(1, namespace="demo", deployment="web")],
    }
    snapshot = build_metric_snapshot(FakePrometheus(data=data), "demo")
    assert snapshot.findings == []
    assert snapshot.containers[0].restarts == 0


def test_many_restarts_without_oom_is_reported() -> None:
    data = {
        "kube_pod_container_status_restarts_total": [sample(5, namespace="demo", pod="x-1", container="x")],
        "kube_pod_container_status_last_terminated_reason": [
            sample(1, namespace="demo", pod="x-1", container="x", reason="Error")
        ],
    }
    findings = build_metric_snapshot(FakePrometheus(data=data), "demo").findings
    assert findings == ["x-1/x: restarted 5 times, last terminated: Error"]


def test_other_waiting_reason_is_reported() -> None:
    data = {
        "kube_pod_container_status_waiting_reason": [
            sample(1, namespace="demo", pod="y-1", container="y", reason="ImagePullBackOff")
        ]
    }
    findings = build_metric_snapshot(FakePrometheus(data=data), "demo").findings
    assert findings == ["y-1/y: waiting (ImagePullBackOff)"]


def test_series_without_pod_or_container_are_ignored() -> None:
    data = {"container_memory_working_set_bytes": [sample(1024, namespace="demo")]}
    assert build_metric_snapshot(FakePrometheus(data=data), "demo").containers == []


def test_failed_query_becomes_a_warning_not_a_failure() -> None:
    reader = FakePrometheus(
        data=oom_scenario(),
        fail_on={"container_cpu_usage_seconds_total": PrometheusQueryError("bad")},
    )
    snapshot = build_metric_snapshot(reader, "demo")
    assert snapshot.warnings == ["cpu: query failed"]
    assert snapshot.containers[0].oom_killed is True
    assert snapshot.containers[0].cpu_cores is None


def test_unreachable_prometheus_propagates() -> None:
    with pytest.raises(PrometheusUnavailableError):
        build_metric_snapshot(FakePrometheus(error=PrometheusUnavailableError("down")), "demo")


def test_every_query_is_limited_to_the_requested_namespace() -> None:
    reader = FakePrometheus()
    build_metric_snapshot(reader, "demo")
    assert len(reader.queries) == 8
    assert all('namespace="demo"' in q for q in reader.queries)


@pytest.mark.parametrize(
    "namespace",
    ['demo"} or vector(1) #', "Demo", "demo space", "", "-demo", "demo-", "a" * 64, "demo\nx"],
)
def test_invalid_namespace_never_reaches_prometheus(namespace: str) -> None:
    reader = FakePrometheus()
    with pytest.raises(ValueError):
        build_metric_snapshot(reader, namespace)
    assert reader.queries == []