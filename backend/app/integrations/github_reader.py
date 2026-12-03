"""Read-only access to the GitHub REST API (GitHub Actions).

Only two GET calls exist: the workflow runs of one repository and the jobs of one
run. Nothing re-runs, cancels or changes anything. The repository is always one
that OpsPilot has registered; it is validated here again before it enters a URL.
"""

import re
from typing import Any, Protocol

import httpx

from app.core.exceptions import (
    GitHubAuthError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubRequestError,
    GitHubUnavailableError,
)
from app.core.redact import sanitize_log_line
from app.integrations.github_models import JobInfo, WorkflowRunInfo

MAX_TEXT_CHARS = 200
MAX_RUNS = 50
MAX_JOBS = 50
API_VERSION = "2022-11-28"

_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_BRANCH = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
_RUN_STATUS = re.compile(r"^(completed|in_progress|queued|success|failure|cancelled|timed_out)$")


class GitHubReader(Protocol):
    """What the rest of OpsPilot may ask of GitHub."""

    def list_runs(
        self, repository: str, branch: str | None = None, status: str | None = None, limit: int = 20
    ) -> list[WorkflowRunInfo]: ...

    def list_jobs(self, repository: str, run_id: int) -> list[JobInfo]: ...


def _text(value: Any, limit: int = MAX_TEXT_CHARS) -> str | None:
    """Text that comes from GitHub is untrusted: cut it and redact secrets."""
    if value is None:
        return None
    return sanitize_log_line(str(value))[:limit]


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _check_repository(repository: str) -> None:
    owner, _, name = repository.partition("/")
    if not _REPOSITORY.fullmatch(repository) or owner in {".", ".."} or name in {".", ".."}:
        raise ValueError("invalid repository")


def _parse_run(item: Any) -> WorkflowRunInfo | None:
    if not isinstance(item, dict):
        return None
    run_id = _number(item.get("id"))
    if run_id is None:
        return None
    actor = item.get("actor")
    login = actor.get("login") if isinstance(actor, dict) else None
    return WorkflowRunInfo(
        run_id=run_id,
        workflow_name=_text(item.get("name"), 100) or "unknown",
        run_number=_number(item.get("run_number")) or 0,
        attempt=_number(item.get("run_attempt")) or 1,
        status=_text(item.get("status"), 30) or "unknown",
        conclusion=_text(item.get("conclusion"), 30),
        branch=_text(item.get("head_branch"), 100),
        event=_text(item.get("event"), 50) or "unknown",
        commit_sha=_text(item.get("head_sha"), 40) or "",
        actor=_text(login, 100),
        created_at=_text(item.get("created_at"), 40),
        updated_at=_text(item.get("updated_at"), 40),
        url=_text(item.get("html_url"), 300),
    )


def _parse_job(item: Any) -> JobInfo | None:
    if not isinstance(item, dict):
        return None
    job_id = _number(item.get("id"))
    if job_id is None:
        return None
    steps = item.get("steps")
    failed: list[str] = []
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict) and step.get("conclusion") == "failure":
                name = _text(step.get("name"), 100)
                if name:
                    failed.append(name)
    return JobInfo(
        job_id=job_id,
        name=_text(item.get("name"), 100) or "unknown",
        status=_text(item.get("status"), 30) or "unknown",
        conclusion=_text(item.get("conclusion"), 30),
        started_at=_text(item.get("started_at"), 40),
        completed_at=_text(item.get("completed_at"), 40),
        failed_steps=failed,
        url=_text(item.get("html_url"), 300),
    )


class GitHubHttpReader:
    """GitHub reader built on httpx. Connects lazily, so GitHub may be unreachable at startup."""

    def __init__(
        self,
        base_url: str = "https://api.github.com",
        token: str | None = None,
        timeout_seconds: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._token = token or None
        # A ready-made client can be injected (tests use httpx.MockTransport).
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout_seconds)

    def close(self) -> None:
        self._client.close()

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _get_json(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        try:
            response = self._client.get(path, params=params, headers=self._headers())
        except httpx.TimeoutException as exc:
            raise GitHubUnavailableError("GitHub request timed out") from exc
        except httpx.HTTPError as exc:
            raise GitHubUnavailableError("GitHub cannot be reached") from exc

        status = response.status_code
        if status == 404:
            raise GitHubNotFoundError("repository or run not found")
        if status == 401:
            raise GitHubAuthError("GitHub rejected the token")
        if status == 429 or (status == 403 and response.headers.get("x-ratelimit-remaining") == "0"):
            raise GitHubRateLimitError("GitHub rate limit reached")
        if status == 403:
            raise GitHubAuthError("GitHub denied the request (token needs Actions read permission)")
        if status >= 500:
            raise GitHubUnavailableError(f"GitHub answered HTTP {status}")
        if status >= 400:
            raise GitHubRequestError(f"GitHub rejected the request (HTTP {status})")
        try:
            body: Any = response.json()
        except ValueError as exc:
            raise GitHubUnavailableError("GitHub returned an unexpected response") from exc
        if not isinstance(body, dict):
            raise GitHubRequestError("GitHub returned an unexpected answer")
        return body

    def list_runs(
        self, repository: str, branch: str | None = None, status: str | None = None, limit: int = 20
    ) -> list[WorkflowRunInfo]:
        """Return the newest workflow runs of a repository, newest first.

        Raises:
            ValueError: repository, branch, status or limit is invalid (no request is sent).
        """
        _check_repository(repository)
        if not 1 <= limit <= MAX_RUNS:
            raise ValueError("limit out of range")
        params = {"per_page": str(limit)}
        if branch is not None:
            if not _BRANCH.fullmatch(branch) or ".." in branch:
                raise ValueError("invalid branch")
            params["branch"] = branch
        if status is not None:
            if not _RUN_STATUS.fullmatch(status):
                raise ValueError("invalid status")
            params["status"] = status
        body = self._get_json(f"/repos/{repository}/actions/runs", params)
        items = body.get("workflow_runs")
        if not isinstance(items, list):
            raise GitHubRequestError("GitHub returned no run list")
        runs = [run for run in (_parse_run(item) for item in items) if run is not None]
        return runs[:limit]

    def list_jobs(self, repository: str, run_id: int) -> list[JobInfo]:
        """Return the jobs (with failed step names) of one workflow run.

        Raises:
            ValueError: repository or run_id is invalid (no request is sent).
        """
        _check_repository(repository)
        if isinstance(run_id, bool) or not isinstance(run_id, int) or run_id < 1:
            raise ValueError("invalid run id")
        body = self._get_json(f"/repos/{repository}/actions/runs/{run_id}/jobs", {"per_page": str(MAX_JOBS)})
        items = body.get("jobs")
        if not isinstance(items, list):
            raise GitHubRequestError("GitHub returned no job list")
        jobs = [job for job in (_parse_job(item) for item in items) if job is not None]
        return jobs[:MAX_JOBS]