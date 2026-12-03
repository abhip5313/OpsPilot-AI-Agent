"""Unit tests for the LogQL builder and log search (fake Loki)."""

import pytest

from app.core.exceptions import LokiUnavailableError
from app.integrations.loki_logs import MAX_LIMIT, MAX_SINCE_SECONDS, build_logql, search_logs
from tests.loki_fakes import FakeLoki, entry


def test_namespace_only() -> None:
    assert build_logql("demo") == '{namespace="demo"}'


def test_all_parts() -> None:
    query = build_logql("demo", application="demo-api", pod="demo-api-1", container="api", contains="OOM")
    assert query == '{namespace="demo",application="demo-api",pod="demo-api-1",container="api"} |= "OOM"'


def test_text_filter_is_escaped() -> None:
    query = build_logql("demo", contains='say "hi" \\')
    assert query == r'{namespace="demo"} |= "say \"hi\" \\"'


@pytest.mark.parametrize(
    "kwargs",
    [
        {"namespace": "Demo"},
        {"namespace": 'demo"}'},
        {"namespace": "demo", "application": "a b"},
        {"namespace": "demo", "application": '"} or {x="'},
        {"namespace": "demo", "pod": "x{"},
        {"namespace": "demo", "container": "C"},
        {"namespace": "demo", "contains": ""},
        {"namespace": "demo", "contains": "a\nb"},
        {"namespace": "demo", "contains": "x" * 101},
    ],
)
def test_invalid_parts_are_rejected(kwargs: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        build_logql(**kwargs)


def test_search_passes_limits_to_loki_and_counts_entries() -> None:
    reader = FakeLoki(entries=[entry("one"), entry("two")])
    result = search_logs(reader, "demo", application="demo-api", since_seconds=3600, limit=20)
    assert reader.calls == [{"logql": '{namespace="demo",application="demo-api"}', "limit": 20, "since_seconds": 3600}]
    assert result.count == 2
    assert result.query == '{namespace="demo",application="demo-api"}'
    assert [e.line for e in result.entries] == ["one", "two"]


def test_search_with_no_logs_is_an_empty_result() -> None:
    result = search_logs(FakeLoki(), "demo")
    assert result.count == 0
    assert result.entries == []


@pytest.mark.parametrize("limit", [0, MAX_LIMIT + 1])
def test_limit_out_of_range(limit: int) -> None:
    reader = FakeLoki()
    with pytest.raises(ValueError):
        search_logs(reader, "demo", limit=limit)
    assert reader.calls == []


@pytest.mark.parametrize("since_seconds", [59, MAX_SINCE_SECONDS + 1])
def test_time_range_out_of_range(since_seconds: int) -> None:
    reader = FakeLoki()
    with pytest.raises(ValueError):
        search_logs(reader, "demo", since_seconds=since_seconds)
    assert reader.calls == []


def test_unreachable_loki_propagates() -> None:
    with pytest.raises(LokiUnavailableError):
        search_logs(FakeLoki(error=LokiUnavailableError("down")), "demo")