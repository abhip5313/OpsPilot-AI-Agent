"""Approval endpoints: ask for a change, then a person approves or rejects it.

APPROVING CHANGES NOTHING in the cluster. An approval only becomes useful to the controlled executor (Step 41), which
runs allowlisted actions only, once, within the validity time. There is still no authentication (Module 5): decided_by
is a name that the caller gives and is kept in the audit log, it is not proof of identity. Keep the server on localhost.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from app.api.deps import ApprovalServiceDep, ApprovalStoreDep
from app.approvals.models import (
    APPROVAL_ID_PATTERN,
    Approval,
    ApprovalPage,
    ApprovalRequest,
    ApprovalStatus,
    ApproveBody,
    DecisionOutcome,
    RejectBody,
)
from app.core.exceptions import ApprovalStoreError, IncidentStoreError, RegistryStoreError
from app.incidents.models import INCIDENT_ID_PATTERN

router = APIRouter(prefix="/api/v1", tags=["approvals"])

ApprovalId = Annotated[str, Path(pattern=APPROVAL_ID_PATTERN)]
IncidentId = Annotated[str, Path(pattern=INCIDENT_ID_PATTERN)]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn store errors into HTTP errors (database details stay in the server log)."""
    try:
        yield
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid approval request") from exc
    except ApprovalStoreError as exc:
        raise HTTPException(status_code=503, detail="The approval database is not available") from exc
    except IncidentStoreError as exc:
        raise HTTPException(status_code=503, detail="The incident database is not available") from exc
    except RegistryStoreError as exc:
        raise HTTPException(status_code=503, detail="The application registry is not available") from exc


def _decision_result(outcome: DecisionOutcome) -> Approval:
    if outcome.kind == "not_found" or outcome.approval is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    if outcome.kind == "expired":
        raise HTTPException(status_code=409, detail="The request has expired: ask again")
    if outcome.kind == "not_pending":
        raise HTTPException(status_code=409, detail=f"The request is already {outcome.approval.status}")
    return outcome.approval


@router.post("/incidents/{incident_id}/approvals", response_model=Approval, status_code=201)
def request_approval(incident_id: IncidentId, body: ApprovalRequest, service: ApprovalServiceDep) -> Approval:
    """Ask for approval of one change (a rollout restart of one Deployment) for an open incident."""
    with _http_errors():
        result = service.request(incident_id, body)
    if result.outcome == "incident_not_found":
        raise HTTPException(status_code=404, detail="Incident not found")
    if result.outcome == "incident_resolved":
        raise HTTPException(status_code=409, detail="The incident is resolved")
    if result.outcome == "application_unavailable":
        raise HTTPException(status_code=409, detail="The application of the incident is not registered or not active")
    if result.approval is None:  # cannot happen: created and duplicate always carry the approval
        raise HTTPException(status_code=500, detail="The request could not be kept")
    if result.outcome == "duplicate":
        raise HTTPException(
            status_code=409,
            detail=f"The same request is already waiting for a decision (approval {result.approval.id})",
        )
    return result.approval


@router.get("/approvals", response_model=ApprovalPage)
def list_approvals(
    store: ApprovalStoreDep,
    status: ApprovalStatus | None = None,
    incident_id: Annotated[str | None, Query(pattern=INCIDENT_ID_PATTERN)] = None,
    application_id: Annotated[str | None, Query(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ApprovalPage:
    """Approvals, newest first. status is pending, approved, rejected, expired or used."""
    with _http_errors():
        return store.list_approvals(status, incident_id, application_id, limit, offset)


@router.get("/approvals/{approval_id}", response_model=Approval)
def get_approval(approval_id: ApprovalId, store: ApprovalStoreDep) -> Approval:
    """One approval."""
    with _http_errors():
        approval = store.get(approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    return approval


@router.post("/approvals/{approval_id}/approve", response_model=Approval)
def approve(approval_id: ApprovalId, body: ApproveBody, service: ApprovalServiceDep) -> Approval:
    """Approve a request that is waiting. Nothing is executed by this call."""
    with _http_errors():
        outcome = service.decide(approval_id, True, body.decided_by, body.comment)
    return _decision_result(outcome)


@router.post("/approvals/{approval_id}/reject", response_model=Approval)
def reject(approval_id: ApprovalId, body: RejectBody, service: ApprovalServiceDep) -> Approval:
    """Reject a request that is waiting. A reason is required."""
    with _http_errors():
        outcome = service.decide(approval_id, False, body.decided_by, body.comment)
    return _decision_result(outcome)