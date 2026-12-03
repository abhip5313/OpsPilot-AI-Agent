"""Unit tests for the Prometheus HTTP reader (httpx.MockTransport, no network)."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import PrometheusQueryError, PrometheusUnavailableError
from app.integrations.prometheus_reader import MAX_SAMPLES, PrometheusHttpReader


def make_reader(handler: Callable[[httpx.Request], httpx.Response]) -> PrometheusHttpReader:
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://prom.test")
    return PrometheusHttpReader("http://prom.test", client=client)


def vector(*items: dict[str, Any]) -> dict[str, Any]:
    return {"status": "success", "data": {"resultType": "vector", "result": list(items)}}


def item(value: str, **labels: str) -> dict[str, Any]:
    return {"metric": labels, "value": [1700000000.0, value]}


def test_query_parses_samples_and_sends_the_promql() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["query"] = request.url.params["query"]
        return httpx.Response(200, json=vector(item("42.5", pod="p1", container="c1")))

    samples = make_reader(handler).query('up{job="x"}')
    assert seen == {"path": "/api/v1/query", "query": 'up{job="x"}'}
    assert len(samples) == 1
    assert samples[0].labels == {"pod": "p1", "container": "c1"}
    assert samples[0].value == 42.5


def test_query_skips_nan_inf_and_malformed_items() -> None:
    body = vector(
        item("NaN", pod="a"),
        item("+Inf", pod="b"),
        item("7", pod="ok"),
        {"metric": {"pod": "no-value"}},
        {"value": [1, "3"]},
        "not-a-dict",  # type: ignore[arg-type]
    )
    samples = make_reader(lambda request: httpx.Response(200, json=body)).query("up")
    assert [s.labels["pod"] for s in samples] == ["ok"]


def test_query_caps_the_number_of_samples() -> None:
    body = vector(*[item("1", pod=f"p{i}") for i in range(MAX_SAMPLES + 50)])
    samples = make_reader(lambda request: httpx.Response(200, json=body)).query("up")
    assert len(samples) == MAX_SAMPLES


def test_bad_query_is_a_query_error() -> None:
    body = {"status": "error", "errorType": "bad_data", "error": "parse error: unexpected end of input"}
    reader = make_reader(lambda request: httpx.Response(400, json=body))
    with pytest.raises(PrometheusQueryError, match="parse error"):
        reader.query("up{")


def test_error_status_with_http_200_is_a_query_error() -> None:
    reader = make_reader(lambda request: httpx.Response(200, json={"status": "error", "error": "nope"}))
    with pytest.raises(PrometheusQueryError):
        reader.query("up")


def test_matrix_result_is_rejected() -> None:
    body = {"status": "success", "data": {"resultType": "matrix", "result": []}}
    reader = make_reader(lambda request: httpx.Response(200, json=body))
    with pytest.raises(PrometheusQueryError):
        reader.query("up[5m]")


def test_server_error_means_unavailable() -> None:
    reader = make_reader(lambda request: httpx.Response(503, text="Service Unavailable"))
    with pytest.raises(PrometheusUnavailableError):
        reader.query("up")


def test_non_json_answer_means_unavailable() -> None:
    reader = make_reader(lambda request: httpx.Response(200, text="<html>proxy error</html>"))
    with pytest.raises(PrometheusUnavailableError):
        reader.query("up")


def test_connection_error_means_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(PrometheusUnavailableError):
        make_reader(handler).query("up")


def test_timeout_means_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(PrometheusUnavailableError, match="timed out"):
        make_reader(handler).query("up")


def test_list_targets_parses_sorts_and_redacts() -> None:
    body = {
        "status": "success",
        "data": {
            "activeTargets": [
                {
                    "labels": {"job": "kubelet-cadvisor"},
                    "health": "down",
                    "lastError": "scrape failed: token=abcdef123456",
                    "scrapeUrl": "https://kubernetes.default.svc:443/metrics/cadvisor",
                },
                {"labels": {"job": "prometheus"}, "health": "up", "lastError": "", "scrapeUrl": "http://localhost:9090/metrics"},
                "garbage",
            ]
        },
    }
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["state"] = request.url.params["state"]
        return httpx.Response(200, json=body)

    targets = make_reader(handler).list_targets()
    assert seen["state"] == "active"
    assert [t.job for t in targets] == ["kubelet-cadvisor", "prometheus"]
    assert targets[0].health == "down"
    assert targets[0].last_error is not None and "abcdef123456" not in targets[0].last_error
    assert targets[1].last_error is None


def test_list_targets_rejects_unexpected_shape() -> None:
    reader = make_reader(lambda request: httpx.Response(200, json={"status": "success", "data": {}}))
    with pytest.raises(PrometheusQueryError):
        reader.list_targets()


def test_settings_default_to_local_port_forward() -> None:
    settings = Settings(_env_file=None)
    assert settings.prometheus_url == "http://127.0.0.1:9090"
    assert settings.prometheus_timeout_seconds == 10.0