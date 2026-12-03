"""A fake GitHub reader for tests (no network)."""

from typing import Any

from app.integrations.github_models import JobInfo, WorkflowRunInfo


def run(
    run_id: int = 1,
    name: str = "CI",
    conclusion: str | None = "success",
    status: str = "completed",
    branch: str = "main",
    actor: str = "abhi",
) -> WorkflowRunInfo:
    return WorkflowRunInfo(
        run_id=run_id,
        workflow_name=name,
        run_number=run_id,
        status=status,
        conclusion=conclusion,
        branch=branch,
        event="push",
        commit_sha="a" * 40,
        actor=actor,
    )


def job(
    job_id: int = 1, name: str = "build", conclusion: str | None = "success", failed_steps: list[str] | None = None
) -> JobInfo:
    return JobInfo(
        job_id=job_id, name=name, status="completed", conclusion=conclusion, failed_steps=failed_steps or []
    )


class FakeGitHub:
    """Returns the prepared runs and jobs and remembers how it was called."""

    def __init__(
        self,
        runs: list[WorkflowRunInfo] | None = None,
        jobs: list[JobInfo] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.runs = runs or []
        self.jobs = jobs or []
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def list_runs(
        self, repository: str, branch: str | None = None, status: str | None = None, limit: int = 20
    ) -> list[WorkflowRunInfo]:
        if self.error is not None:
            raise self.error
        self.calls.append({"repository": repository, "branch": branch, "status": status, "limit": limit})
        return list(self.runs)

    def list_jobs(self, repository: str, run_id: int) -> list[JobInfo]:
        if self.error is not None:
            raise self.error
        self.calls.append({"repository": repository, "run_id": run_id})
        return list(self.jobs)