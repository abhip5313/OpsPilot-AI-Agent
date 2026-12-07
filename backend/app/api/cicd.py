"""Read-only CI/CD endpoints backed by the GitHub Actions API."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from app.api.deps import GitHubReaderDep, RegistryStoreDep
from app.core.audit import audit_event
from app.core.exceptions import (
    GitHubAuthError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubRequestError,
    GitHubUnavailableError,
)
from app.core.exceptions import RegistryStoreError
from app.events.github import UnknownApplicationError
from app.integrations.github_ci import BRANCH_PATTERN, RUN_STATUS_PATTERN, pipeline_status, run_jobs
from app.integrations.github_models import PipelineStatus, RunJobs
from app.integrations.github_reader import MAX_RUNS

router = APIRouter(prefix="/api/v1/cicd", tags=["cicd"])

ApplicationPath = Annotated[str, Path(pattern=r"^[a-z0-9][a-z0-9-]{1,40}$")]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn GitHub integration errors into HTTP errors."""
    try:
        yield
    except RegistryStoreError as exc:
        raise HTTPException(status_code=503, detail="The registry database is not available") from exc
    except UnknownApplicationError as exc:
        raise HTTPException(status_code=404, detail="Application is not registered") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid CI/CD parameters") from exc
    except GitHubNotFoundError as exc:
        raise HTTPException(
            status_code=404, detail="Repository or run not found (a private repository needs GITHUB_TOKEN)"
        ) from exc
    except GitHubRateLimitError as exc:
        raise HTTPException(status_code=429, detail="GitHub rate limit reached, try again later") from exc
    except GitHubAuthError as exc:
        raise HTTPException(status_code=502, detail="GitHub denied the request (check GITHUB_TOKEN)") from exc
    except GitHubRequestError as exc:
        raise HTTPException(status_code=502, detail="GitHub rejected the request") from exc
    except GitHubUnavailableError as exc:
        raise HTTPException(status_code=503, detail="GitHub is not available") from exc


@router.get("/applications/{application_id}/runs", response_model=PipelineStatus)
def get_runs(
    application_id: ApplicationPath,
    reader: GitHubReaderDep,
    registry: RegistryStoreDep,
    branch: Annotated[str | None, Query(pattern=BRANCH_PATTERN)] = None,
    status: Annotated[str | None, Query(pattern=RUN_STATUS_PATTERN)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_RUNS)] = 20,
) -> PipelineStatus:
    """Recent GitHub Actions runs of one registered application (newest first)."""
    with _http_errors():
        result = pipeline_status(reader, application_id, branch=branch, status=status, limit=limit, registry=registry)
    audit_event(
        "cicd_runs_read",
        application=application_id,
        branch=branch,
        status=status,
        count=result.total,
        failed=result.failed,
    )
    return result


@router.get("/applications/{application_id}/runs/{run_id}/jobs", response_model=RunJobs)
def get_run_jobs(
    application_id: ApplicationPath,
    run_id: Annotated[int, Path(ge=1)],
    reader: GitHubReaderDep,
    registry: RegistryStoreDep,
) -> RunJobs:
    """Jobs of one run (with failed step names) of a registered application."""
    with _http_errors():
        result = run_jobs(reader, application_id, run_id, registry)
    audit_event("cicd_jobs_read", application=application_id, run_id=run_id, jobs=len(result.jobs))
    return result