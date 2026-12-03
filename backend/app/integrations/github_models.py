"""Data models returned by the GitHub Actions integration."""

from pydantic import BaseModel, Field


class WorkflowRunInfo(BaseModel):
    """One GitHub Actions workflow run."""

    run_id: int
    workflow_name: str
    run_number: int
    attempt: int = 1
    status: str  # queued, in_progress, completed
    conclusion: str | None = None  # success, failure, cancelled, timed_out, ... (None while running)
    branch: str | None = None
    event: str  # push, pull_request, workflow_dispatch, ...
    commit_sha: str
    actor: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    url: str | None = None


class JobInfo(BaseModel):
    """One job of a run. failed_steps lists the steps whose conclusion is failure."""

    job_id: int
    name: str
    status: str
    conclusion: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    failed_steps: list[str] = Field(default_factory=list)
    url: str | None = None


class PipelineStatus(BaseModel):
    """Recent CI/CD runs of one application. runs are newest first.

    findings are plain sentences built by fixed rules (no LLM).
    """

    application_id: str
    repository: str
    environment: str
    total: int
    failed: int
    latest_by_workflow: list[WorkflowRunInfo]
    runs: list[WorkflowRunInfo]
    findings: list[str] = Field(default_factory=list)


class RunJobs(BaseModel):
    """The jobs of one run, with findings about the failed ones."""

    application_id: str
    repository: str
    run_id: int
    jobs: list[JobInfo]
    findings: list[str] = Field(default_factory=list)