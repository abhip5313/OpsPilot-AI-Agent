"""Execution endpoints: dry-run and execute an APPROVED change, and read what was done.

This is the only part of the API that can change a cluster, and only when EXECUTOR_ENABLED=true. The change must have
been approved by a person (see approvals), it runs once, only for an allowlisted action, after a server-side dry run.
The caller types the Deployment name again (confirm_deployment). There is still no authentication (Module 5): keep the
server on localhost. Every attempt, also a refused one, is saved and can be read with GET /api/v1/executions.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from app.auth.deps import ActorDep, acting_as
from fastapi import APIRouter, HTTPException, Path, Query

from app.api.deps import ExecutionStoreDep, ExecutorDep
from app.approvals.models import APPROVAL_ID_PATTERN
from app.core.exceptions import ApprovalStoreError, ExecutionStoreError, RegistryStoreError
from app.incidents.models import INCIDENT_ID_PATTERN
from app.remediation.models import (
    EXECUTION_ID_PATTERN,
    Execution,
    ExecutionPage,
    ExecutionRequest,
    ExecutionResult,
)

router = APIRouter(prefix="/api/v1", tags=["executions"])

ApprovalId = Annotated[str, Path(pattern=APPROVAL_ID_PATTERN)]
ExecutionId = Annotated[str, Path(pattern=EXECUTION_ID_PATTERN)]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn store errors into HTTP errors (database details stay in the server log)."""
    try:
        yield
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid execution request") from exc
    except ExecutionStoreError as exc:
        raise HTTPException(status_code=503, detail="The execution database is not available") from exc
    except ApprovalStoreError as exc:
        raise HTTPException(status_code=503, detail="The approval database is not available") from exc
    except RegistryStoreError as exc:
        raise HTTPException(status_code=503, detail="The application registry is not available") from exc


def _answer(result: ExecutionResult) -> Execution:
    """200 with the saved attempt when it worked, 404 / 409 / 502 otherwise (the attempt is saved in every case)."""
    if result.kind == "not_found" or result.execution is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    execution = result.execution
    if result.kind == "ok":
        return execution
    detail = f"{execution.message} (code {execution.code}, execution {execution.id})"
    if result.kind == "refused":
        raise HTTPException(status_code=409, detail=detail)
    raise HTTPException(status_code=502, detail=detail)


@router.post("/approvals/{approval_id}/dry-run", response_model=Execution)
def dry_run(approval_id: ApprovalId, body: ExecutionRequest, executor: ExecutorDep, actor: ActorDep) -> Execution:
    """Check an approved change and let the cluster validate it (server-side dry run). Nothing is changed or spent."""
    body = body.model_copy(update={"executed_by": acting_as(body.executed_by, actor)})
    with _http_errors():
        result = executor.dry_run(approval_id, body)
    return _answer(result)


@router.post("/approvals/{approval_id}/execute", response_model=Execution)
def execute(approval_id: ApprovalId, body: ExecutionRequest, executor: ExecutorDep, actor: ActorDep) -> Execution:
    """Make an approved change, once. The cluster is changed only if every check and the dry run passed."""
    body = body.model_copy(update={"executed_by": acting_as(body.executed_by, actor)})
    with _http_errors():
        result = executor.execute(approval_id, body)
    return _answer(result)


@router.get("/executions", response_model=ExecutionPage)
def list_executions(
    store: ExecutionStoreDep,
    approval_id: Annotated[str | None, Query(pattern=APPROVAL_ID_PATTERN)] = None,
    incident_id: Annotated[str | None, Query(pattern=INCIDENT_ID_PATTERN)] = None,
    application_id: Annotated[str | None, Query(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")] = None,
    status: Annotated[str | None, Query(pattern=r"^(refused|dry_run_ok|dry_run_failed|succeeded|failed)$")] = None,
    mode: Annotated[str | None, Query(pattern=r"^(dry_run|execute)$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ExecutionPage:
    """Attempts, newest first."""
    with _http_errors():
        return store.list_executions(approval_id, incident_id, application_id, status, mode, limit, offset)


@router.get("/executions/{execution_id}", response_model=Execution)
def get_execution(execution_id: ExecutionId, store: ExecutionStoreDep) -> Execution:
    """One attempt."""
    with _http_errors():
        execution = store.get(execution_id)
    if execution is None:
        raise HTTPException(status_code=404, detail="Execution not found")
    return execution