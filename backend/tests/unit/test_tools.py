"""Unit tests for the read-only tools."""

import json
from datetime import datetime

import pytest
from langchain_core.tools import ToolException
from pydantic import ValidationError

from app.tools.read_only import (
    get_application_info,
    get_current_time,
    get_pod_status,
    get_read_only_tools,
    get_recent_logs,
)


def test_current_time_is_iso_with_timezone() -> None:
    parsed = datetime.fromisoformat(get_current_time.invoke({}))
    assert parsed.tzinfo is not None


def test_application_info_for_known_app() -> None:
    data = json.loads(get_application_info.invoke({"application_id": "demo-api"}))
    assert data["environment"] == "staging"
    assert data["namespace"] == "demo"


def test_application_info_for_unknown_app() -> None:
    data = json.loads(get_application_info.invoke({"application_id": "does-not-exist"}))
    assert "error" in data


def test_recent_logs_returns_requested_number_of_lines() -> None:
    output = get_recent_logs.invoke({"application_id": "demo-api", "lines": 5})
    assert len(output.splitlines()) == 5


def test_recent_logs_rejects_too_many_lines() -> None:
    with pytest.raises((ValidationError, ToolException)):
        get_recent_logs.invoke({"application_id": "demo-api", "lines": 500})


def test_pod_status_shows_crashloop() -> None:
    data = json.loads(get_pod_status.invoke({"application_id": "demo-api"}))
    assert data["waiting_reason"] == "CrashLoopBackOff"
    assert data["last_termination_reason"] == "OOMKilled"


def test_invalid_application_id_is_rejected() -> None:
    with pytest.raises((ValidationError, ToolException)):
        get_pod_status.invoke({"application_id": "BAD ID; rm -rf /"})


def test_registry_contains_only_expected_tools() -> None:
    names = sorted(t.name for t in get_read_only_tools())
    assert names == [
        "get_application_info",
        "get_current_time",
        "get_pod_status",
        "get_recent_logs",
    ]
