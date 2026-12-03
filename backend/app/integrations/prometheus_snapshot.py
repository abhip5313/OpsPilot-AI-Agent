"""Pre-built metric snapshot of one namespace.

Collects the evidence a root-cause analysis needs: restarts, last termination
reason (OOMKilled), waiting reason (CrashLoopBackOff), memory and CPU usage,
memory limit and deployment replicas. The PromQL strings are fixed templates;
the only variable part is the namespace, which is validated as a Kubernetes
namespace name (so it cannot contain quotes or operators).
"""

import re
from datetime import datetime, timezone

from app.core.exceptions import PrometheusQueryError
from app.integrations.prometheus_models import (
    ContainerMetrics,
    DeploymentMetrics,
    MetricSnapshot,
    PromSample,
)
from app.integrations.prometheus_reader import PrometheusReader

# A Kubernetes namespace is a DNS label: lowercase letters, digits and '-'.
NAMESPACE_PATTERN = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"
_NAMESPACE = re.compile(NAMESPACE_PATTERN)

MIB = 1024 * 1024
HIGH_MEMORY_RATIO = 0.9
MANY_RESTARTS = 3


def _queries(namespace: str) -> dict[str, str]:
    """Build the fixed PromQL templates for one (already validated) namespace."""
    ns = f'namespace="{namespace}"'
    live = f'{ns},container!="",container!="POD"'
    return {
        "restarts": f"kube_pod_container_status_restarts_total{{{ns}}}",
        "last_terminated": f"kube_pod_container_status_last_terminated_reason{{{ns}}} == 1",
        "waiting": f"kube_pod_container_status_waiting_reason{{{ns}}} == 1",
        "memory": f"container_memory_working_set_bytes{{{live}}}",
        "cpu": f"sum by (pod, container) (rate(container_cpu_usage_seconds_total{{{live}}}[2m]))",
        "memory_limit": f'kube_pod_container_resource_limits{{{ns},resource="memory"}}',
        "desired": f"kube_deployment_spec_replicas{{{ns}}}",
        "available": f"kube_deployment_status_replicas_available{{{ns}}}",
    }


def _findings(containers: list[ContainerMetrics], deployments: list[DeploymentMetrics]) -> list[str]:
    """Turn the numbers into short evidence sentences using fixed rules."""
    out: list[str] = []
    for c in containers:
        name = f"{c.pod}/{c.container}"
        restarts = c.restarts or 0
        if c.oom_killed:
            limit = f", memory limit {c.memory_limit_mib:.0f} MiB" if c.memory_limit_mib is not None else ""
            out.append(f"{name}: last terminated with OOMKilled ({restarts} restarts{limit})")
        if c.crash_looping:
            out.append(f"{name}: CrashLoopBackOff")
        elif c.waiting_reason and c.waiting_reason != "ContainerCreating":
            out.append(f"{name}: waiting ({c.waiting_reason})")
        if restarts >= MANY_RESTARTS and not c.oom_killed:
            reason = f", last terminated: {c.last_terminated_reason}" if c.last_terminated_reason else ""
            out.append(f"{name}: restarted {restarts} times{reason}")
        if c.memory_mib is not None and c.memory_limit_mib:
            ratio = c.memory_mib / c.memory_limit_mib
            if ratio >= HIGH_MEMORY_RATIO:
                out.append(f"{name}: memory at {ratio:.0%} of its {c.memory_limit_mib:.0f} MiB limit")
    for d in deployments:
        if not d.healthy:
            available = "?" if d.available_replicas is None else str(d.available_replicas)
            desired = "?" if d.desired_replicas is None else str(d.desired_replicas)
            out.append(f"deployment {d.name}: {available}/{desired} replicas available")
    return out


def build_metric_snapshot(reader: PrometheusReader, namespace: str) -> MetricSnapshot:
    """Query Prometheus for one namespace and merge the answers per container.

    A query that Prometheus rejects becomes a warning and the rest still runs.
    If Prometheus cannot be reached at all, PrometheusUnavailableError propagates.

    Raises:
        ValueError: the namespace is not a valid Kubernetes namespace name.
    """
    if not _NAMESPACE.fullmatch(namespace):
        raise ValueError("invalid namespace name")

    warnings: list[str] = []
    answers: dict[str, list[PromSample]] = {}
    for name, promql in _queries(namespace).items():
        try:
            answers[name] = reader.query(promql)
        except PrometheusQueryError:
            warnings.append(f"{name}: query failed")
            answers[name] = []

    containers: dict[tuple[str, str], ContainerMetrics] = {}

    def entry(sample: PromSample) -> ContainerMetrics | None:
        pod = sample.labels.get("pod")
        container = sample.labels.get("container")
        if not pod or not container:
            return None
        key = (pod, container)
        if key not in containers:
            containers[key] = ContainerMetrics(pod=pod, container=container)
        return containers[key]

    for sample in answers["restarts"]:
        item = entry(sample)
        if item is not None:
            item.restarts = int(sample.value)
    for sample in answers["last_terminated"]:
        item = entry(sample)
        if item is not None:
            item.last_terminated_reason = sample.labels.get("reason")
    for sample in answers["waiting"]:
        item = entry(sample)
        if item is not None:
            item.waiting_reason = sample.labels.get("reason")
    for sample in answers["memory"]:
        item = entry(sample)
        if item is not None:
            mib = round(sample.value / MIB, 1)
            item.memory_mib = mib if item.memory_mib is None else max(item.memory_mib, mib)
    for sample in answers["cpu"]:
        item = entry(sample)
        if item is not None:
            item.cpu_cores = round(sample.value, 4)
    for sample in answers["memory_limit"]:
        item = entry(sample)
        if item is not None:
            item.memory_limit_mib = round(sample.value / MIB, 1)

    for item in containers.values():
        item.oom_killed = item.last_terminated_reason == "OOMKilled"
        item.crash_looping = item.waiting_reason == "CrashLoopBackOff"

    desired = {s.labels["deployment"]: int(s.value) for s in answers["desired"] if "deployment" in s.labels}
    available = {s.labels["deployment"]: int(s.value) for s in answers["available"] if "deployment" in s.labels}
    deployments = [
        DeploymentMetrics(
            name=name,
            desired_replicas=desired.get(name),
            available_replicas=available.get(name),
            healthy=name in desired and name in available and available[name] >= desired[name],
        )
        for name in sorted(set(desired) | set(available))
    ]

    ordered = [containers[key] for key in sorted(containers)]
    return MetricSnapshot(
        namespace=namespace,
        taken_at=datetime.now(timezone.utc).isoformat(),
        containers=ordered,
        deployments=deployments,
        findings=_findings(ordered, deployments),
        warnings=warnings,
    )