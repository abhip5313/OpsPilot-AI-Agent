"""A fake Prometheus reader for tests (no network, no cluster)."""

from app.integrations.prometheus_models import PromSample, TargetInfo

MIB = 1024 * 1024


def sample(value: float, **labels: str) -> PromSample:
    return PromSample(labels=labels, value=value)


class FakePrometheus:
    """Answers a query with the samples registered for the metric name it contains."""

    def __init__(
        self,
        data: dict[str, list[PromSample]] | None = None,
        targets: list[TargetInfo] | None = None,
        error: Exception | None = None,
        fail_on: dict[str, Exception] | None = None,
    ) -> None:
        self.data = data or {}
        self.targets = targets or []
        self.error = error
        self.fail_on = fail_on or {}
        self.queries: list[str] = []

    def query(self, promql: str) -> list[PromSample]:
        if self.error is not None:
            raise self.error
        self.queries.append(promql)
        for metric, exc in self.fail_on.items():
            if metric in promql:
                raise exc
        for metric, samples in self.data.items():
            if metric in promql:
                return list(samples)
        return []

    def list_targets(self) -> list[TargetInfo]:
        if self.error is not None:
            raise self.error
        return list(self.targets)


def oom_scenario() -> dict[str, list[PromSample]]:
    """demo-api is OOMKilled and crash looping; demo-web is healthy."""
    api = {"namespace": "demo", "pod": "demo-api-abc", "container": "api"}
    web = {"namespace": "demo", "pod": "demo-web-xyz", "container": "web"}
    return {
        "kube_pod_container_status_restarts_total": [sample(7, **api), sample(1, **web)],
        "kube_pod_container_status_last_terminated_reason": [sample(1, reason="OOMKilled", **api)],
        "kube_pod_container_status_waiting_reason": [sample(1, reason="CrashLoopBackOff", **api)],
        "container_memory_working_set_bytes": [sample(60 * MIB, **api), sample(3 * MIB, **web)],
        "container_cpu_usage_seconds_total": [sample(0.02, pod="demo-api-abc", container="api")],
        "kube_pod_container_resource_limits": [sample(64 * MIB, resource="memory", **api)],
        "kube_deployment_spec_replicas": [
            sample(1, namespace="demo", deployment="demo-api"),
            sample(1, namespace="demo", deployment="demo-web"),
        ],
        "kube_deployment_status_replicas_available": [
            sample(0, namespace="demo", deployment="demo-api"),
            sample(1, namespace="demo", deployment="demo-web"),
        ],
    }