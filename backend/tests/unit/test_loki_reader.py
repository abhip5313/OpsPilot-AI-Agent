"""Unit tests for the Loki HTTP reader (httpx.MockTransport, no network)."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import LokiQueryError, LokiUnavailableError
from app.integrations.loki_reader import LokiHttpReader


def make_reader(handler: Callable[[httpx.Request], httpx.Response]) -> LokiHttpReader:
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://loki.test")
    return LokiHttpReader("http://loki.test", client=client)


def streams(*items: Any) -> dict[str, Any]:
    return {"status": "success", "data": {"resultType": "streams", "result": list(items)}}


def stream(labels: dict[str, str], *values: tuple[str, str]) -> dict[str, Any]:
    return {"stream": labels, "values": [list(value) for value in values]}


def test_query_logs_parses_sorts_and_sends_the_right_parameters() -> None:
    seen: dict[str, Any] = {}
    labels_a = {"namespace": "demo", "pod": "p1", "container": "api", "application": "demo-api"}
    labels_b = {"namespace": "demo", "pod": "p2", "container": "web", "application": "demo-web"}
    body = streams(
        stream(labels_a, ("1700000002000000000", "second\n"), ("1700000000000000000", "first")),
        stream(labels_b, ("1700000001123456789", "middle")),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json=body)

    entries = make_reader(handler).query_logs('{namespace="demo"}', limit=50, since_seconds=900)

    assert seen["path"] == "/loki/api/v1/query_range"
    assert seen["params"] == {
        "query": '{namespace="demo"}',
        "limit": "50",
        "since": "900s",
        "direction": "backward",
    }
    assert [e.line for e in entries] == ["first", "middle", "second"]
    assert entries[0].timestamp == "2023-11-14T22:13:20+00:00"
    assert entries[1].timestamp == "2023-11-14T22:13:21.123456+00:00"
    assert (entries[1].pod, entries[1].container, entries[1].application) == ("p2", "web", "demo-web")
    assert entries[0].namespace == "demo"


def test_query_logs_keeps_only_the_newest_limit_lines() -> None:
    values = [(f"170000000{i}000000000", f"line {i}") for i in range(5)]
    body = streams(stream({"namespace": "demo"}, *values))
    entries = make_reader(lambda request: httpx.Response(200, json=body)).query_logs("{}", limit=3, since_seconds=60)
    assert [e.line for e in entries] == ["line 2", "line 3", "line 4"]


def test_log_lines_are_redacted() -> None:
    body = streams(stream({"namespace": "demo"}, ("1700000000000000000", "login failed password=hunter2 user=bob")))
    entries = make_reader(lambda request: httpx.Response(200, json=body)).query_logs("{}", limit=10, since_seconds=60)
    assert "hunter2" not in entries[0].line
    assert "[REDACTED]" in entries[0].line


def test_malformed_values_and_streams_are_skipped() -> None:
    good = stream({"namespace": "demo"}, ("1700000000000000000", "ok"))
    broken = {
        "stream": {"namespace": "demo"},
        "values": [["not-a-number", "x"], ["1700000000000000000"], "text", ["1700000000000000001", "ok2"]],
    }
    body = streams(good, broken, "garbage", {"stream": "nope", "values": []}, {"stream": {}, "values": "nope"})
    entries = make_reader(lambda request: httpx.Response(200, json=body)).query_logs("{}", limit=10, since_seconds=60)
    assert [e.line for e in entries] == ["ok", "ok2"]


def test_bad_query_is_a_query_error_with_lokis_explanation() -> None:
    reader = make_reader(lambda request: httpx.Response(400, text="parse error at line 1, col 1: syntax error"))
    with pytest.raises(LokiQueryError, match="parse error"):
        reader.query_logs("{", limit=10, since_seconds=60)


def test_matrix_result_is_rejected() -> None:
    body = {"status": "success", "data": {"resultType": "matrix", "result": []}}
    reader = make_reader(lambda request: httpx.Response(200, json=body))
    with pytest.raises(LokiQueryError):
        reader.query_logs("{}", limit=10, since_seconds=60)


def test_error_status_is_a_query_error() -> None:
    reader = make_reader(lambda request: httpx.Response(200, json={"status": "error"}))
    with pytest.raises(LokiQueryError):
        reader.query_logs("{}", limit=10, since_seconds=60)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_server_side_problems_mean_unavailable(status: int) -> None:
    reader = make_reader(lambda request: httpx.Response(status, text="busy"))
    with pytest.raises(LokiUnavailableError):
        reader.query_logs("{}", limit=10, since_seconds=60)


def test_non_json_answer_means_unavailable() -> None:
    reader = make_reader(lambda request: httpx.Response(200, text="<html>proxy error</html>"))
    with pytest.raises(LokiUnavailableError):
        reader.query_logs("{}", limit=10, since_seconds=60)


def test_connection_error_means_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(LokiUnavailableError):
        make_reader(handler).query_logs("{}", limit=10, since_seconds=60)


def test_timeout_means_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(LokiUnavailableError, match="timed out"):
        make_reader(handler).query_logs("{}", limit=10, since_seconds=60)


def test_label_values_are_sorted_unique_and_strings_only() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        return httpx.Response(200, json={"status": "success", "data": ["demo-web", "demo-api", "demo-api", 5]})

    values = make_reader(handler).label_values("application")
    assert seen["path"] == "/loki/api/v1/label/application/values"
    assert values == ["demo-api", "demo-web"]


@pytest.mark.parametrize("label", ["bad label", "x/../y", "", "1abc", "a" * 65])
def test_invalid_label_name_is_rejected_before_any_request(label: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    with pytest.raises(ValueError):
        make_reader(handler).label_values(label)


def test_settings_default_to_local_port_forward() -> None:
    settings = Settings(_env_file=None)
    assert settings.loki_url == "http://127.0.0.1:3100"
    assert settings.loki_timeout_seconds == 15.0