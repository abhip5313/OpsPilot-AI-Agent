"""Rules for asking for an approval. Deciding is done by the store (one atomic step).

A request is made for an existing, not resolved incident of a registered, active application. The namespace and the
cluster come from the incident and the registry, never from the person who asks, so a request cannot point at another
namespace. The request is linked to the latest root cause analysis of the incident, if there is one.
"""

from dataclasses import dataclass
from typing import Literal

from app.approvals.models import Approval, ApprovalRequest, DecisionOutcome, NewApproval
from app.approvals.store import ApprovalStore
from app.core.redact import redact_secrets
from app.incidents.store import IncidentStore
from app.registry.store import RegistryStore


@dataclass(frozen=True)
class RequestResult:
    """What happened to a request."""

    outcome: Literal["created", "duplicate", "incident_not_found", "incident_resolved", "application_unavailable"]
    approval: Approval | None = None


class ApprovalService:
    """Asks for and records decisions about changes."""

    def __init__(self, approvals: ApprovalStore, incidents: IncidentStore, registry: RegistryStore) -> None:
        self._approvals = approvals
        self._incidents = incidents
        self._registry = registry

    def request(self, incident_id: str, body: ApprovalRequest) -> RequestResult:
        """Ask for approval of one change.

        Raises:
            IncidentStoreError, RegistryStoreError, ApprovalStoreError: a database failed.
        """
        incident = self._incidents.get(incident_id)
        if incident is None:
            return RequestResult("incident_not_found")
        if incident.status == "resolved":
            return RequestResult("incident_resolved")
        application = self._registry.get_application(incident.application_id)
        if application is None or not application.active:
            return RequestResult("application_unavailable")
        analyses = self._incidents.list_analyses(incident_id, limit=1) or []
        latest = analyses[0] if analyses else None
        created = self._approvals.create(
            NewApproval(
                incident_id=incident.id,
                analysis_id=latest.id if latest is not None else None,
                root_cause_id=latest.root_cause_id if latest is not None else None,
                application_id=incident.application_id,
                environment=incident.environment,
                cluster_id=application.cluster_id,
                namespace=incident.namespace or application.namespace,
                action_type=body.action_type,
                deployment=body.deployment,
                reason=redact_secrets(body.reason),
                requested_by=body.requested_by,
            )
        )
        return RequestResult(created.kind, created.approval)

    def decide(self, approval_id: str, approve: bool, decided_by: str, comment: str | None) -> DecisionOutcome:
        """Approve or reject. Approving changes nothing in the cluster."""
        return self._approvals.decide(approval_id, approve, decided_by, comment)