"""Verification after a change: did the rollout restart fix the problem?

It only READS the cluster (the read-only reader of the cluster, never the executor's write kubeconfig) and decides with
the rules of checks.py. While the rollout is still running the check is repeated every poll_seconds, at most
wait_seconds (the caller's wish, never more than max_wait_seconds).

When the verdict is resolved and the incident is still open or investigating, the incident is resolved: a resolution
written by a person is never replaced. Nothing here changes the cluster.
"""

import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone

from app.core.audit import audit_event
from app.core.exceptions import ClusterNotConfiguredError, IncidentStoreError, KubernetesError
from app.incidents.models import IncidentStatus, IncidentUpdate
from app.incidents.store import IncidentRuleError, IncidentStore
from app.integrations.cluster_readers import ClusterReaders
from app.remediation.models import Execution
from app.remediation.store import ExecutionStore
from app.verification.checks import evaluate, parse_time, pods_of_deployment
from app.verification.models import (
    NewVerification,
    Observation,
    VerificationRequest,
    VerificationResult,
)
from app.verification.store import VerificationStore

logger = logging.getLogger("opspilot.verification")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RolloutVerifier:
    """Verifies a successful rollout restart."""

    def __init__(
        self,
        executions: ExecutionStore,
        verifications: VerificationStore,
        readers: ClusterReaders,
        incidents: IncidentStore,
        max_wait_seconds: int = 120,
        poll_seconds: int = 5,
        auto_resolve: bool = True,
        clock: Callable[[], datetime] = _utc_now,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._executions = executions
        self._verifications = verifications
        self._readers = readers
        self._incidents = incidents
        self._max_wait = max_wait_seconds
        self._poll = max(1, poll_seconds)
        self._auto_resolve = auto_resolve
        self._clock = clock
        self._sleep = sleep

    def verify(self, execution_id: str, request: VerificationRequest) -> VerificationResult:
        """Look at the cluster after a successful execution and save the verdict.

        Raises:
            ExecutionStoreError, VerificationStoreError: a database failed.
        """
        execution = self._executions.get(execution_id)
        if execution is None:
            audit_event("verification_refused", execution_id=execution_id, code="execution_not_found")
            return VerificationResult("not_found")
        refusal = self._refusal(execution)
        if refusal is not None:
            code, message = refusal
            audit_event(
                "verification_refused",
                execution_id=execution.id,
                incident_id=execution.incident_id,
                code=code,
                verified_by=request.verified_by,
            )
            return VerificationResult("refused", code=code, message=message)
        restarted_at = parse_time(execution.restarted_at)
        if restarted_at is None:  # _refusal checked this; kept for the type checker
            return VerificationResult("refused", code="no_restart_time", message="The execution has no restart time.")

        started = self._clock()
        attempts_allowed = min(request.wait_seconds, self._max_wait) // self._poll + 1
        observation = Observation(verdict="unknown", message="The cluster was not read.")
        attempts = 0
        for attempt in range(attempts_allowed):
            attempts += 1
            observation = self._observe(execution, restarted_at)
            if observation.verdict in ("resolved", "not_resolved"):
                break
            if attempt + 1 < attempts_allowed:
                self._sleep(self._poll)

        incident_resolved = False
        message = observation.message
        if observation.verdict == "resolved" and self._auto_resolve:
            incident_resolved, note = self._resolve_incident(execution, observation.message)
            if note:
                message = f"{message} {note}"

        saved = self._verifications.record(
            NewVerification(
                execution_id=execution.id,
                approval_id=execution.approval_id,
                incident_id=execution.incident_id,
                application_id=execution.application_id,
                cluster_id=execution.cluster_id,
                namespace=execution.namespace,
                deployment=execution.deployment,
                verified_by=request.verified_by,
                verdict=observation.verdict,
                message=message[:500],
                attempts=attempts,
                incident_resolved=incident_resolved,
                observation=observation.model_dump(),
                started_at=started,
                finished_at=self._clock(),
            )
        )
        return VerificationResult("ok", saved)

    # ---- internals ----

    @staticmethod
    def _refusal(execution: Execution) -> tuple[str, str] | None:
        if execution.mode != "execute" or execution.status != "succeeded":
            return (
                "execution_not_verifiable",
                "Only an execution that really changed the cluster (mode execute, status succeeded) can be verified.",
            )
        if parse_time(execution.restarted_at) is None:
            return "no_restart_time", "The execution has no readable restart time."
        return None

    def _observe(self, execution: Execution, restarted_at: datetime) -> Observation:
        """One read-only look at the cluster. A problem with the cluster gives the verdict unknown, never an exception."""
        try:
            reader = self._readers.for_cluster(execution.cluster_id)
            deployments = reader.list_deployments(execution.namespace)
            pods = reader.list_pods(execution.namespace)
        except ClusterNotConfiguredError as exc:
            return Observation(verdict="unknown", message=f"The cluster cannot be read: {exc}")
        except KubernetesError as exc:
            return Observation(verdict="unknown", message=f"The cluster cannot be read: {exc}")
        except Exception as exc:  # the registry database or anything unexpected must not lose the verification
            logger.warning("Verification could not read the cluster (%s)", type(exc).__name__)
            return Observation(verdict="unknown", message="The cluster cannot be read right now.")
        deployment = next((item for item in deployments if item.name == execution.deployment), None)
        return evaluate(deployment, pods_of_deployment(pods, execution.deployment), restarted_at)

    def _resolve_incident(self, execution: Execution, reason: str) -> tuple[bool, str]:
        """Resolve the incident. Returns (resolved by this verification, a note for the message)."""
        try:
            incident = self._incidents.get(execution.incident_id)
            if incident is None:
                return False, "The incident no longer exists."
            if incident.status == IncidentStatus.RESOLVED.value:
                return False, "The incident was already resolved."
            if incident.resolution and incident.resolution.strip():
                update = IncidentUpdate(status=IncidentStatus.RESOLVED)  # a written resolution is kept
            else:
                text = (
                    f"Verified automatically after the approved rollout restart of {execution.deployment} "
                    f"(execution {execution.id}): {reason}"
                )
                update = IncidentUpdate(status=IncidentStatus.RESOLVED, resolution=text[:2000])
            if self._incidents.update(execution.incident_id, update) is None:
                return False, "The incident no longer exists."
        except (IncidentStoreError, IncidentRuleError) as exc:
            logger.warning("The incident could not be resolved (%s)", type(exc).__name__)
            return False, "The incident could not be resolved."
        audit_event(
            "incident_resolved_by_verification",
            incident_id=execution.incident_id,
            application_id=execution.application_id,
            execution_id=execution.id,
        )
        return True, "The incident was resolved."