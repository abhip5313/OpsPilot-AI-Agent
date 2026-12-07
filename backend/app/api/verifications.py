"""Verification endpoints: did the approved restart fix the problem? Read-only for the cluster.

POST /api/v1/executions/{id}/verify reads the cluster (with the read-only reader) and saves a verdict. If the verdict is
resolved, the incident is resolved too (VERIFY_AUTO_RESOLVE). Nothing is changed in the cluster.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from app.auth.deps import ActorDep, acting_as
from fastapi import APIRouter, HTTPException, Path, Query

from app.api.deps import VerificationStoreDep, VerifierDep
from app.core.exceptions import ExecutionStoreError, IncidentStoreError, VerificationStoreError
from app.incidents.models import INCIDENT_ID_PATTERN
from app.remediation.models import EXECUTION_ID_PATTERN
from app.verification.models import (
    VERIFICATION_ID_PATTERN,
    Verification,
    VerificationPage,
    VerificationRequest,
)

router = APIRouter(prefix="/api/v1", tags=["verification"])

ExecutionId = Annotated[str, Path(pattern=EXECUTION_ID_PATTERN)]
VerificationId = Annotated[str, Path(pattern=VERIFICATION_ID_PATTERN)]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn store errors into HTTP errors (database details stay in the server log)."""
    try:
        yield
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid verification request") from exc
    except VerificationStoreError as exc:
        raise HTTPException(status_code=503, detail="The verification database is not available") from exc
    except ExecutionStoreError as exc:
        raise HTTPException(status_code=503, detail="The execution database is not available") from exc
    except IncidentStoreError as exc:
        raise HTTPException(status_code=503, detail="The incident database is not available") from exc


@router.post("/executions/{execution_id}/verify", response_model=Verification)
def verify_execution(
    execution_id: ExecutionId, body: VerificationRequest, verifier: VerifierDep, actor: ActorDep
) -> Verification:
    """Check whether the restart fixed the problem and save the verdict (200). 404 unknown execution, 409 not verifiable."""
    body = body.model_copy(update={"verified_by": acting_as(body.verified_by, actor)})
    with _http_errors():
        result = verifier.verify(execution_id, body)
    if result.kind == "not_found":
        raise HTTPException(status_code=404, detail="Execution not found")
    if result.kind == "refused" or result.verification is None:
        raise HTTPException(status_code=409, detail=f"{result.message} (code {result.code})")
    return result.verification


@router.get("/verifications", response_model=VerificationPage)
def list_verifications(
    store: VerificationStoreDep,
    execution_id: Annotated[str | None, Query(pattern=EXECUTION_ID_PATTERN)] = None,
    incident_id: Annotated[str | None, Query(pattern=INCIDENT_ID_PATTERN)] = None,
    application_id: Annotated[str | None, Query(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")] = None,
    verdict: Annotated[str | None, Query(pattern=r"^(resolved|not_resolved|pending|unknown)$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> VerificationPage:
    """Verifications, newest first."""
    with _http_errors():
        return store.list_verifications(execution_id, incident_id, application_id, verdict, limit, offset)


@router.get("/verifications/{verification_id}", response_model=Verification)
def get_verification(verification_id: VerificationId, store: VerificationStoreDep) -> Verification:
    """One verification, with what the cluster looked like."""
    with _http_errors():
        verification = store.get(verification_id)
    if verification is None:
        raise HTTPException(status_code=404, detail="Verification not found")
    return verification