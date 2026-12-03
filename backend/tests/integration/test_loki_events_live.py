"""Live tests: need Loki + Alloy in kind reachable on LOKI_URL (default http://127.0.0.1:3100).

Start the port-forward first:
    kubectl --context kind-local -n monitoring port-forward svc/loki 3100:3100
"""

import pytest

from app.core.config import Settings
from app.core.exceptions import LokiUnavailableError
from app.integrations.loki_events import search_events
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


def test_demo_api_events_are_found_and_parsed(reader: LokiHttpReader) -> None:
    result = search_events(reader, "demo", application="demo-api", since_seconds=24 * 3600, limit=50)
    assert result.count > 0
    assert all(e.namespace == "demo" for e in result.entries)
    assert all(e.reason is not None for e in result.entries)


def test_demo_api_backoff_warning_is_found(reader: LokiHttpReader) -> None:
    result = search_events(
        reader, "demo", application="demo-api", warnings_only=True, since_seconds=24 * 3600, limit=50
    )
    assert result.warning_count > 0
    assert any(e.reason == "BackOff" for e in result.entries)