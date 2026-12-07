"""Approval endpoints: ask for a change, then a person approves or rejects it.

APPROVING CHANGES NOTHING in the cluster. An approval only becomes useful to the controlled executor (Step 41), which
runs allowlisted actions only, once, within the validity time. With AUTH_ENABLED=true the logged-in user is the one who
acts (the name in the body is replaced); with login off, decided_by is a name that the caller gives and it is not proof of
identity, so keep the server on localhost.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from app.auth.deps import ActorDep, acting_as
from app.core.config import Settings
from app.api.deps import SettingsDep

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


def _refuse_own_request(
    store: ApprovalStoreDep, approval_id: str, decided_by: str, actor: str | None, settings: Settings
) -> None:
    """With login on, the person who asked for a change can not approve it (four eyes), unless the setting allows it."""
    if actor is None or settings.auth_allow_self_approval:
        return
    with _http_errors():
        existing = store.get(approval_id)
    if existing is not None and existing.requested_by == decided_by:
        raise HTTPException(status_code=403, detail="You can not approve your own request. Ask another approver.")


def _decision_result(outcome: DecisionOutcome) -> Approval:
    if outcome.kind == "not_found" or outcome.approval is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    if outcome.kind == "expired":
        raise HTTPException(status_code=409, detail="The request has expired: ask again")
    if outcome.kind == "not_pending":
        raise HTTPException(status_code=409, detail=f"The request is already {outcome.approval.status}")
    return outcome.approval


@router.post("/incidents/{incident_id}/approvals", response_model=Approval, status_code=201)
def request_approval(
    incident_id: IncidentId, body: ApprovalRequest, service: ApprovalServiceDep, actor: ActorDep
) -> Approval:
    """Ask for approval of one change (a rollout restart of one Deployment) for an open incident."""
    body = body.model_copy(update={"requested_by": acting_as(body.requested_by, actor)})  # login on: the logged-in user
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
def approve(
    approval_id: ApprovalId,
    body: ApproveBody,
    service: ApprovalServiceDep,
    store: ApprovalStoreDep,
    actor: ActorDep,
    settings: SettingsDep,
) -> Approval:
    """Approve a request that is waiting. Nothing is executed by this call."""
    decided_by = acting_as(body.decided_by, actor)
    _refuse_own_request(store, approval_id, decided_by, actor, settings)
    with _http_errors():
        outcome = service.decide(approval_id, True, decided_by, body.comment)
    return _decision_result(outcome)


@router.post("/approvals/{approval_id}/reject", response_model=Approval)
def reject(approval_id: ApprovalId, body: RejectBody, service: ApprovalServiceDep, actor: ActorDep) -> Approval:
    """Reject a request that is waiting. A reason is required. (Anyone with the role may reject, also their own request.)"""
    with _http_errors():
        outcome = service.decide(approval_id, False, acting_as(body.decided_by, actor), body.comment)
    return _decision_result(outcome)