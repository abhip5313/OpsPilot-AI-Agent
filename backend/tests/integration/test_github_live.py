"""Live tests: need internet. They read a public repository without a token (60 requests per hour).

If the rate limit is used up or GitHub cannot be reached, the tests are skipped.
"""

import pytest

from app.core.exceptions import GitHubRateLimitError, GitHubUnavailableError
from app.integrations.github_reader import GitHubHttpReader

pytestmark = pytest.mark.integration

PUBLIC_REPOSITORY = "actions/checkout"
RUNS_TO_TRY = 10  # the newest completed run can be one without jobs (for example a run that never started)


@pytest.fixture
def reader() -> GitHubHttpReader:
    return GitHubHttpReader()


def test_public_repository_runs_are_found(reader: GitHubHttpReader) -> None:
    try:
        runs = reader.list_runs(PUBLIC_REPOSITORY, limit=5)
    except (GitHubUnavailableError, GitHubRateLimitError):
        pytest.skip("GitHub is not reachable or the rate limit is used up")
    assert runs
    assert all(r.run_id > 0 and r.workflow_name for r in runs)


def test_public_run_jobs_are_found(reader: GitHubHttpReader) -> None:
    try:
        runs = reader.list_runs(PUBLIC_REPOSITORY, status="completed", limit=RUNS_TO_TRY)
        assert runs
        jobs: list = []
        for run in runs:
            jobs = reader.list_jobs(PUBLIC_REPOSITORY, run.run_id)
            if jobs:
                break
    except (GitHubUnavailableError, GitHubRateLimitError):
        pytest.skip("GitHub is not reachable or the rate limit is used up")
    if not jobs:
        pytest.skip(f"none of the newest {RUNS_TO_TRY} completed runs of {PUBLIC_REPOSITORY} has jobs")
    assert all(j.name for j in jobs)