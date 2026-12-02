"""Unit tests for converting GitHub payloads into OpsEvents."""

from typing import Any

import pytest

from app.events.github import (
    InvalidPayloadError,
    UnknownApplicationError,
    UnsupportedEventError,
    parse_github_event,
)
from app.events.models import EventSource

REPO = {"full_name": "example/demo-api"}


def test_push_event() -> None:
    payload: dict[str, Any] = {
        "ref": "refs/heads/main",
        "after": "abc123",
        "repository": REPO,
        "head_commit": {"id": "abc123", "message": "fix cache"},
        "pusher": {"name": "dev"},
    }
    event = parse_github_event("push", "d-1", payload)
    assert event.source == EventSource.GITHUB
    assert event.event_type == "github.push"
    assert event.application_id == "demo-api"
    assert event.environment == "staging"
    assert event.dedup_key == "github:d-1"
    assert event.data["branch"] == "main"
    assert event.data["message"] == "fix cache"


def test_pull_request_event() -> None:
    payload: dict[str, Any] = {
        "action": "opened",
        "number": 7,
        "repository": REPO,
        "pull_request": {
            "title": "Add cache limit",
            "user": {"login": "dev"},
            "head": {"ref": "feature"},
            "base": {"ref": "main"},
            "merged": False,
            "html_url": "https://github.com/example/demo-api/pull/7",
        },
    }
    event = parse_github_event("pull_request", "d-2", payload)
    assert event.event_type == "github.pull_request"
    assert event.data["number"] == 7
    assert event.data["source_branch"] == "feature"
    assert event.data["target_branch"] == "main"


def test_failed_workflow_has_error_severity() -> None:
    payload: dict[str, Any] = {
        "action": "completed",
        "repository": REPO,
        "workflow_run": {"id": 99, "name": "CI", "conclusion": "failure", "head_branch": "main", "head_sha": "abc"},
    }
    event = parse_github_event("workflow_run", "d-3", payload)
    assert event.severity_hint == "error"
    assert event.data["conclusion"] == "failure"


def test_successful_workflow_has_info_severity() -> None:
    payload: dict[str, Any] = {
        "action": "completed",
        "repository": REPO,
        "workflow_run": {"id": 100, "name": "CI", "conclusion": "success"},
    }
    assert parse_github_event("workflow_run", "d-4", payload).severity_hint == "info"


def test_unknown_repository_raises() -> None:
    payload: dict[str, Any] = {"repository": {"full_name": "someone/else"}}
    with pytest.raises(UnknownApplicationError):
        parse_github_event("push", "d-5", payload)


def test_unsupported_event_raises() -> None:
    with pytest.raises(UnsupportedEventError):
        parse_github_event("issues", "d-6", {"repository": REPO})


def test_missing_repository_raises() -> None:
    with pytest.raises(InvalidPayloadError):
        parse_github_event("push", "d-7", {"ref": "refs/heads/main"})


def test_long_commit_message_is_clipped() -> None:
    payload: dict[str, Any] = {
        "ref": "refs/heads/main",
        "repository": REPO,
        "head_commit": {"id": "abc", "message": "x" * 500},
    }
    event = parse_github_event("push", "d-8", payload)
    assert len(event.data["message"]) == 200
