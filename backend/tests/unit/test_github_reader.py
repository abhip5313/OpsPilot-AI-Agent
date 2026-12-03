"""Unit tests for the GitHub HTTP reader (httpx.MockTransport, no network)."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import (
    GitHubAuthError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubRequestError,
    GitHubUnavailableError,
)
from app.integrations.github_reader import GitHubHttpReader


def make_reader(handler: Callable[[httpx.Request], httpx.Response], token: str | None = None) -> GitHubHttpReader:
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://github.test")
    return GitHubHttpReader("http://github.test", token=token, client=client)


RUN = {
    "id": 42,
    "name": "CI",
    "run_number": 7,
    "run_attempt": 2,
    "status": "completed",
    "conclusion": "failure",
    "head_branch": "main",
    "event": "push",
    "head_sha": "abcdef1234567890abcdef1234567890abcdef12",
    "actor": {"login": "abhi"},
    "created_at": "2026-12-03T05:00:00Z",
    "updated_at": "2026-12-03T05:05:00Z",
    "html_url": "https://github.com/example/demo-api/actions/runs/42",
}


def test_list_runs_sends_the_right_request_and_parses() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["params"] = dict(request.url.params)
        seen["headers"] = request.headers
        return httpx.Response(200, json={"total_count": 1, "workflow_runs": [RUN]})

    runs = make_reader(handler).list_runs("example/demo-api", branch="main", status="failure", limit=5)

    assert seen["path"] == "/repos/example/demo-api/actions/runs"
    assert seen["params"] == {"per_page": "5", "branch": "main", "status": "failure"}
    assert seen["headers"]["accept"] == "application/vnd.github+json"
    assert seen["headers"]["x-github-api-version"] == "2022-11-28"
    assert "authorization" not in seen["headers"]
    run = runs[0]
    assert (run.run_id, run.workflow_name, run.run_number, run.attempt) == (42, "CI", 7, 2)
    assert (run.status, run.conclusion, run.branch, run.actor) == ("completed", "failure", "main", "abhi")
    assert run.commit_sha.startswith("abcdef1")


def test_token_is_sent_as_bearer_header_only_when_configured() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"workflow_runs": []})

    make_reader(handler, token="ghp_testtoken").list_runs("example/demo-api")
    assert seen["auth"] == "Bearer ghp_testtoken"


def test_malformed_runs_are_skipped_and_text_is_redacted() -> None:
    odd = dict(RUN, id=43, name="deploy password=hunter2")
    body = {"workflow_runs": ["garbage", {"name": "no id"}, {"id": True}, RUN, odd]}
    runs = make_reader(lambda request: httpx.Response(200, json=body)).list_runs("example/demo-api")
    assert [r.run_id for r in runs] == [42, 43]
    assert "hunter2" not in runs[1].workflow_name


def test_list_jobs_parses_failed_steps() -> None:
    seen: dict[str, Any] = {}
    body = {
        "jobs": [
            {
                "id": 9,
                "name": "build",
                "status": "completed",
                "conclusion": "failure",
                "steps": [
                    {"name": "Checkout", "conclusion": "success"},
                    {"name": "Run tests", "conclusion": "failure"},
                    "junk",
                ],
            },
            {"name": "no id"},
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        return httpx.Response(200, json=body)

    jobs = make_reader(handler).list_jobs("example/demo-api", 42)
    assert seen["path"] == "/repos/example/demo-api/actions/runs/42/jobs"
    assert len(jobs) == 1
    assert (jobs[0].name, jobs[0].conclusion, jobs[0].failed_steps) == ("build", "failure", ["Run tests"])


@pytest.mark.parametrize(
    ("status", "headers", "error"),
    [
        (404, {}, GitHubNotFoundError),
        (401, {}, GitHubAuthError),
        (403, {}, GitHubAuthError),
        (403, {"x-ratelimit-remaining": "0"}, GitHubRateLimitError),
        (429, {}, GitHubRateLimitError),
        (422, {}, GitHubRequestError),
        (500, {}, GitHubUnavailableError),
        (503, {}, GitHubUnavailableError),
    ],
)
def test_http_statuses_map_to_errors(status: int, headers: dict[str, str], error: type[Exception]) -> None:
    reader = make_reader(lambda request: httpx.Response(status, headers=headers, json={"message": "x"}))
    with pytest.raises(error):
        reader.list_runs("example/demo-api")


def test_non_json_and_unexpected_shapes() -> None:
    with pytest.raises(GitHubUnavailableError):
        make_reader(lambda request: httpx.Response(200, text="<html>proxy</html>")).list_runs("example/demo-api")
    with pytest.raises(GitHubRequestError):
        make_reader(lambda request: httpx.Response(200, json=["list"])).list_runs("example/demo-api")
    with pytest.raises(GitHubRequestError):
        make_reader(lambda request: httpx.Response(200, json={"workflow_runs": "nope"})).list_runs("example/demo-api")
    with pytest.raises(GitHubRequestError):
        make_reader(lambda request: httpx.Response(200, json={"jobs": 5})).list_jobs("example/demo-api", 1)


def test_connection_error_and_timeout_mean_unavailable() -> None:
    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(GitHubUnavailableError):
        make_reader(refused).list_runs("example/demo-api")
    with pytest.raises(GitHubUnavailableError, match="timed out"):
        make_reader(slow).list_runs("example/demo-api")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"repository": "nope"},
        {"repository": "a/b/c"},
        {"repository": "../etc"},
        {"repository": "owner/.."},
        {"repository": "owner/repo name"},
        {"repository": "example/demo-api", "branch": "a..b"},
        {"repository": "example/demo-api", "branch": "x y"},
        {"repository": "example/demo-api", "status": "bogus"},
        {"repository": "example/demo-api", "limit": 0},
        {"repository": "example/demo-api", "limit": 51},
    ],
)
def test_invalid_list_runs_input_sends_no_request(kwargs: dict[str, Any]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    with pytest.raises(ValueError):
        make_reader(handler).list_runs(**kwargs)


@pytest.mark.parametrize("run_id", [0, -1, True])
def test_invalid_run_id_sends_no_request(run_id: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    with pytest.raises(ValueError):
        make_reader(handler).list_jobs("example/demo-api", run_id)


def test_settings_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.github_token is None
    assert settings.github_api_url == "https://api.github.com"
    assert settings.github_timeout_seconds == 15.0