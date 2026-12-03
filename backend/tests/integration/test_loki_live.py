"""Live tests: need Loki + Alloy in kind reachable on LOKI_URL (default http://127.0.0.1:3100).

Start the port-forward first:
    kubectl --context kind-local -n monitoring port-forward svc/loki 3100:3100
"""

import pytest

from app.core.config import Settings
from app.core.exceptions import LokiUnavailableError
from app.integrations.loki_logs import search_logs
from app.integrations.loki_reader import LokiHttpReader

pytestmark = pytest.mark.integration


@pytest.fixture
def reader() -> LokiHttpReader:
    settings = Settings(_env_file=None)
    loki = LokiHttpReader(settings.loki_url, timeout_seconds=settings.loki_timeout_seconds)
    try:
        loki.label_values("namespace")
    except LokiUnavailableError:
        pytest.skip("Loki is not reachable (start the kubectl port-forward)")
    return loki


def test_demo_applications_have_logs(reader: LokiHttpReader) -> None:
    applications = reader.label_values("application")
    assert "demo-api" in applications
    assert "demo-web" in applications


def test_demo_web_logs_are_found_with_labels(reader: LokiHttpReader) -> None:
    result = search_logs(reader, "demo", application="demo-web", since_seconds=900, limit=20)
    assert result.count > 0
    assert all(e.application == "demo-web" and e.namespace == "demo" for e in result.entries)


def test_demo_api_stress_logs_are_found(reader: LokiHttpReader) -> None:
    result = search_logs(reader, "demo", application="demo-api", since_seconds=3600, limit=50)
    assert result.count > 0
    assert any("stress" in e.line for e in result.entries)