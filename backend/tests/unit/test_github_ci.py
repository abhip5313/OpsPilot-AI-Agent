"""Unit tests for the CI/CD status service (fake GitHub)."""

import pytest

from app.core.exceptions import GitHubUnavailableError
from app.events.github import UnknownApplicationError
from app.integrations.github_ci import pipeline_status, run_jobs
from tests.github_fakes import FakeGitHub, job, run


def test_uses_the_registered_repository_not_one_from_the_caller() -> None:
    reader = FakeGitHub(runs=[run()])
    result = pipeline_status(reader, "demo-api", branch="main", status="failure", limit=10)
    assert reader.calls == [{"repository": "example/demo-api", "branch": "main", "status": "failure", "limit": 10}]
    assert (result.repository, result.environment) == ("example/demo-api", "staging")


def test_failed_latest_run_and_failure_count_are_findings() -> None:
    reader = FakeGitHub(runs=[run(3, "CI", "failure"), run(2, "CI", "success"), run(1, "Deploy", "success")])
    result = pipeline_status(reader, "demo-api")
    assert (result.total, result.failed) == (3, 1)
    assert [r.workflow_name for r in result.latest_by_workflow] == ["CI", "Deploy"]
    assert result.findings == [
        "ci: workflow CI on branch main (run #3, commit aaaaaaa, by abhi) failure",
        "ci: 1 of 3 recent runs failed",
    ]


def test_an_old_failure_is_not_reported_for_a_workflow_that_recovered() -> None:
    reader = FakeGitHub(runs=[run(2, "CI", "success"), run(1, "CI", "failure")])
    result = pipeline_status(reader, "demo-api")
    assert result.findings == ["ci: 1 of 2 recent runs failed"]


def test_cancelled_and_running_runs() -> None:
    reader = FakeGitHub(
        runs=[run(3, "Build", None, status="in_progress"), run(2, "Test", "cancelled"), run(1, "Lint", "success")]
    )
    findings = pipeline_status(reader, "demo-api").findings
    assert "ci: workflow Build on branch main (run #3, commit aaaaaaa, by abhi) is in progress" in findings
    assert "ci: workflow Test on branch main (run #2, commit aaaaaaa, by abhi) was cancelled" in findings


def test_timed_out_counts_as_failed() -> None:
    result = pipeline_status(FakeGitHub(runs=[run(1, "CI", "timed_out")]), "demo-api")
    assert result.failed == 1
    assert result.findings[0].endswith("timed_out")


def test_no_runs_is_a_finding() -> None:
    result = pipeline_status(FakeGitHub(), "demo-api")
    assert (result.total, result.failed, result.findings) == (0, 0, ["ci: no workflow runs found"])


def test_unknown_application_never_calls_github() -> None:
    reader = FakeGitHub()
    with pytest.raises(UnknownApplicationError):
        pipeline_status(reader, "nope-app")
    with pytest.raises(UnknownApplicationError):
        run_jobs(reader, "nope-app", 1)
    assert reader.calls == []


@pytest.mark.parametrize("limit", [0, 51])
def test_limit_out_of_range(limit: int) -> None:
    reader = FakeGitHub()
    with pytest.raises(ValueError):
        pipeline_status(reader, "demo-api", limit=limit)
    assert reader.calls == []


def test_failed_job_findings_name_the_step() -> None:
    reader = FakeGitHub(jobs=[job(1, "build", "failure", ["Run tests"]), job(2, "lint", "success")])
    result = run_jobs(reader, "demo-api", 42)
    assert reader.calls == [{"repository": "example/demo-api", "run_id": 42}]
    assert result.findings == ["ci: job build failure at step Run tests"]
    assert len(result.jobs) == 2


def test_github_problems_propagate() -> None:
    with pytest.raises(GitHubUnavailableError):
        pipeline_status(FakeGitHub(error=GitHubUnavailableError("down")), "demo-api")