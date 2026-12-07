"""CI/CD status of one registered application, built on a GitHubReader.

The repository comes from the application registry, never from the caller.
"""

from app.events.github import FAILED_CONCLUSIONS, UnknownApplicationError
from app.integrations.github_models import JobInfo, PipelineStatus, RunJobs, WorkflowRunInfo
from app.integrations.github_reader import MAX_RUNS, GitHubReader
from app.registry.store import RegistryStore
from app.tools.sample_data import SAMPLE_APPLICATIONS

RUN_STATUS_PATTERN = r"^(completed|in_progress|queued|success|failure|cancelled|timed_out)$"
BRANCH_PATTERN = r"^[A-Za-z0-9._/-]{1,100}$"
RUNNING_STATUSES = frozenset({"queued", "in_progress"})


def _registered(application_id: str, registry: RegistryStore | None = None) -> tuple[str, str]:
    """Return (repository, environment) of a registered application.

    Raises:
        UnknownApplicationError: the application is not registered.
    """
    if registry is not None:
        application = registry.get_application(application_id)
        if application is None or not application.repository:
            raise UnknownApplicationError(application_id)
        return application.repository, application.environment
    info = SAMPLE_APPLICATIONS.get(application_id)
    if info is None or not info.get("repository"):
        raise UnknownApplicationError(application_id)
    return info["repository"], info["environment"]


def _latest_by_workflow(runs: list[WorkflowRunInfo]) -> list[WorkflowRunInfo]:
    """The newest run of every workflow (runs are newest first)."""
    seen: dict[str, WorkflowRunInfo] = {}
    for run in runs:
        seen.setdefault(run.workflow_name, run)
    return list(seen.values())


def _describe(run: WorkflowRunInfo) -> str:
    return (
        f"workflow {run.workflow_name} on branch {run.branch or 'unknown'} "
        f"(run #{run.run_number}, commit {run.commit_sha[:7]}, by {run.actor or 'unknown'})"
    )


def _findings(runs: list[WorkflowRunInfo], latest: list[WorkflowRunInfo], failed: int) -> list[str]:
    if not runs:
        return ["ci: no workflow runs found"]
    out: list[str] = []
    for run in latest:
        if run.status == "completed" and run.conclusion in FAILED_CONCLUSIONS:
            out.append(f"ci: {_describe(run)} {run.conclusion}")
        elif run.status == "completed" and run.conclusion == "cancelled":
            out.append(f"ci: {_describe(run)} was cancelled")
        elif run.status in RUNNING_STATUSES:
            out.append(f"ci: {_describe(run)} is {run.status.replace('_', ' ')}")
    if failed:
        out.append(f"ci: {failed} of {len(runs)} recent runs failed")
    return out


def pipeline_status(
    reader: GitHubReader,
    application_id: str,
    branch: str | None = None,
    status: str | None = None,
    limit: int = 20,
    registry: RegistryStore | None = None,
) -> PipelineStatus:
    """Recent workflow runs of one application, with rule-based findings.

    Raises:
        UnknownApplicationError: the application is not registered.
        ValueError: invalid branch, status or limit.
        GitHubError: GitHub problems (see core.exceptions).
    """
    repository, environment = _registered(application_id, registry)
    if not 1 <= limit <= MAX_RUNS:
        raise ValueError("limit out of range")
    runs = reader.list_runs(repository, branch=branch, status=status, limit=limit)
    latest = _latest_by_workflow(runs)
    failed = sum(1 for run in runs if run.status == "completed" and run.conclusion in FAILED_CONCLUSIONS)
    return PipelineStatus(
        application_id=application_id,
        repository=repository,
        environment=environment,
        total=len(runs),
        failed=failed,
        latest_by_workflow=latest,
        runs=runs,
        findings=_findings(runs, latest, failed),
    )


def _job_findings(jobs: list[JobInfo]) -> list[str]:
    out: list[str] = []
    for job in jobs:
        if job.conclusion in FAILED_CONCLUSIONS:
            where = f" at step {', '.join(job.failed_steps)}" if job.failed_steps else ""
            out.append(f"ci: job {job.name} {job.conclusion}{where}")
    return out


def run_jobs(reader: GitHubReader, application_id: str, run_id: int, registry: RegistryStore | None = None) -> RunJobs:
    """Jobs of one run of an application's repository, with findings about failed jobs.

    Raises:
        UnknownApplicationError: the application is not registered.
        ValueError: invalid run id.
        GitHubError: GitHub problems (see core.exceptions).
    """
    repository, _ = _registered(application_id, registry)
    jobs = reader.list_jobs(repository, run_id)
    return RunJobs(
        application_id=application_id,
        repository=repository,
        run_id=run_id,
        jobs=jobs,
        findings=_job_findings(jobs),
    )