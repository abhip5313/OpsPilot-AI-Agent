"""Live tests: need Prometheus in kind reachable on PROMETHEUS_URL (default http://127.0.0.1:9090).

Start the port-forward first:
    kubectl --context kind-local -n monitoring port-forward svc/prometheus 9090:9090
"""

import pytest

from app.core.config import Settings
from app.core.exceptions import PrometheusUnavailableError
from app.integrations.prometheus_reader import PrometheusHttpReader
from app.integrations.prometheus_snapshot import build_metric_snapshot

pytestmark = pytest.mark.integration


@pytest.fixture
def reader() -> PrometheusHttpReader:
    settings = Settings(_env_file=None)
    prometheus = PrometheusHttpReader(settings.prometheus_url, timeout_seconds=settings.prometheus_timeout_seconds)
    try:
        prometheus.list_targets()
    except PrometheusUnavailableError:
        pytest.skip("Prometheus is not reachable (start the kubectl port-forward)")
    return prometheus


def test_all_scrape_targets_are_up(reader: PrometheusHttpReader) -> None:
    health = {target.job: target.health for target in reader.list_targets()}
    assert health.get("prometheus") == "up"
    assert health.get("kube-state-metrics") == "up"
    assert health.get("kubelet-cadvisor") == "up"


def test_demo_api_oomkilled_is_visible(reader: PrometheusHttpReader) -> None:
    snapshot = build_metric_snapshot(reader, "demo")
    assert snapshot.warnings == []
    api = [c for c in snapshot.containers if c.pod.startswith("demo-api")]
    assert api and api[0].oom_killed is True
    assert any(c.pod.startswith("demo-web") for c in snapshot.containers)