"""The controlled executor: runs ONE approved, allowlisted change, once, after a dry run.

Every step below must pass, in this order, before the cluster is changed. A failed step refuses the request, saves the
attempt (also a refusal is kept) and sends nothing to the cluster.

 1. the executor is switched on (EXECUTOR_ENABLED)
 2. the person typed the Deployment name again (confirm_deployment)
 3. the approval is approved, not used and not expired
 4. the action is in the allowlist (actions.py)
 5. the namespace is not protected and is in EXECUTOR_ALLOWED_NAMESPACES (if that list is set)
 6. the application is still registered, active, in the same cluster and namespace as when it was approved
 7. the same Deployment was not restarted within the cooldown (execute only)
 8. the cluster has its own executor kubeconfig (never the default or the read-only one)
 9. the Deployment exists and is not paused
10. the cluster accepts a server-side DRY RUN of the change (the approval is not spent if it does not)
dry_run mode stops here. execute continues:
11. the approval is spent (an atomic, single-use step: a second try is refused, even at the same moment)
12. the change is applied

The approval is spent BEFORE the change, so a change is made at most once. If the change itself fails, the approval is
spent anyway and a new request is needed: a person looks at what happened before anything is tried again.
Only one execution runs at a time. Verification after the change is Step 42.
"""

import logging
import threading
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from typing import Any

from app.approvals.models import Approval
from app.approvals.store import ApprovalStore
from app.core.audit import audit_event
from app.core.exceptions import (
    ClusterNotConfiguredError,
    KubernetesError,
    KubernetesForbiddenError,
    KubernetesNotFoundError,
)
from app.registry.store import RegistryStore
from app.remediation.actions import ALLOWED_ACTIONS, namespace_problem
from app.remediation.cluster_writers import ClusterWriters
from app.remediation.models import (
    ExecutionMode,
    ExecutionRequest,
    ExecutionResult,
    ExecutionStatus,
    NewExecution,
)
from app.remediation.store import ExecutionStore

logger = logging.getLogger("opspilot.executor")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RemediationExecutor:
    """Dry-runs and executes approved changes."""

    def __init__(
        self,
        approvals: ApprovalStore,
        registry: RegistryStore,
        writers: ClusterWriters,
        executions: ExecutionStore,
        enabled: bool = False,
        allowed_namespaces: Sequence[str] = (),
        cooldown_seconds: int = 300,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._approvals = approvals
        self._registry = registry
        self._writers = writers
        self._executions = executions
        self._enabled = enabled
        self._allowed = tuple(allowed_namespaces)
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._lock = threading.Lock()  # one execution at a time

    def dry_run(self, approval_id: str, request: ExecutionRequest) -> ExecutionResult:
        """Check everything and ask the cluster for a server-side dry run. Changes nothing and spends nothing."""
        return self._run(approval_id, request, "dry_run")

    def execute(self, approval_id: str, request: ExecutionRequest) -> ExecutionResult:
        """Restart the Deployment of an approved request, once.

        Raises:
            ApprovalStoreError, RegistryStoreError, ExecutionStoreError: a database failed.
        """
        return self._run(approval_id, request, "execute")

    # ---- internals ----

    def _finish(
        self,
        approval: Approval,
        request: ExecutionRequest,
        mode: ExecutionMode,
        started: datetime,
        status: ExecutionStatus,
        code: str | None,
        message: str,
        restarted_at: str | None = None,
        before: dict[str, Any] | None = None,
    ) -> ExecutionResult:
        execution = self._executions.record(
            NewExecution(
                mode=mode,
                status=status,
                code=code,
                message=message[:500],
                approval_id=approval.id,
                incident_id=approval.incident_id,
                application_id=approval.application_id,
                cluster_id=approval.cluster_id,
                namespace=approval.namespace,
                action_type=approval.action_type,
                deployment=approval.deployment,
                executed_by=request.executed_by,
                restarted_at=restarted_at,
                before=before,
                started_at=started,
                finished_at=self._clock(),
            )
        )
        if status in ("succeeded", "dry_run_ok"):
            return ExecutionResult("ok", execution)
        return ExecutionResult("refused" if status == "refused" else "failed", execution)

    def _run(self, approval_id: str, request: ExecutionRequest, mode: ExecutionMode) -> ExecutionResult:
        approval = self._approvals.get(approval_id)
        if approval is None:
            audit_event("execution_refused", approval_id=approval_id, code="approval_not_found", executed_by=request.executed_by)
            return ExecutionResult("not_found")
        with self._lock:
            return self._locked(approval, request, mode)

    def _locked(self, approval: Approval, request: ExecutionRequest, mode: ExecutionMode) -> ExecutionResult:
        started = self._clock()

        def refuse(code: str, message: str) -> ExecutionResult:
            return self._finish(approval, request, mode, started, "refused", code, message)

        if not self._enabled:
            return refuse("executor_disabled", "The executor is switched off (EXECUTOR_ENABLED=false).")
        if request.confirm_deployment != approval.deployment:
            return refuse("confirmation_mismatch", "The confirmed Deployment name does not match the approval.")

        # the approval is read again inside the lock: the status may have changed while waiting
        current = self._approvals.get(approval.id)
        if current is None:
            return ExecutionResult("not_found")
        approval = current
        if approval.status != "approved":
            return refuse(
                f"approval_{approval.status}",
                f"The approval is {approval.status}. Only an approved, unused and valid approval can be executed.",
            )
        if approval.action_type not in ALLOWED_ACTIONS:
            return refuse("action_not_allowed", f"The action '{approval.action_type}' is not in the allowlist.")
        problem = namespace_problem(approval.namespace, self._allowed)
        if problem is not None:
            return refuse(problem, f"The namespace '{approval.namespace}' may not be changed by the executor.")

        application = self._registry.get_application(approval.application_id)
        if (
            application is None
            or not application.active
            or application.cluster_id != approval.cluster_id
            or application.namespace != approval.namespace
        ):
            return refuse(
                "application_changed",
                "The application is not registered and active in the same cluster and namespace as when it was approved.",
            )

        if mode == "execute" and self._cooldown > 0:
            last = self._executions.last_success_at(approval.cluster_id, approval.namespace, approval.deployment)
            if last is not None and (self._clock() - last).total_seconds() < self._cooldown:
                return refuse("cooldown", f"This Deployment was restarted less than {self._cooldown} seconds ago.")

        try:
            writer = self._writers.for_cluster(approval.cluster_id)
        except ClusterNotConfiguredError:
            return refuse("cluster_not_writable", "No executor kubeconfig is configured for this cluster (EXECUTOR_KUBECONFIGS).")

        try:
            before = writer.read_deployment(approval.namespace, approval.deployment)
        except KubernetesNotFoundError:
            return refuse("deployment_not_found", f"The Deployment '{approval.deployment}' does not exist in this namespace.")
        except KubernetesForbiddenError:
            return refuse("writer_forbidden", "The executor account may not read this Deployment.")
        except KubernetesError as exc:
            return refuse("cluster_unavailable", str(exc))
        before_data = before.model_dump()
        if before.paused:
            return refuse("deployment_paused", "The Deployment is paused: a restart would not roll out.")

        try:
            writer.restart_deployment(approval.namespace, approval.deployment, dry_run=True)
        except KubernetesError as exc:
            return self._finish(
                approval, request, mode, started, "dry_run_failed", "dry_run_failed", f"The dry run failed: {exc}", before=before_data
            )
        if mode == "dry_run":
            return self._finish(
                approval, request, mode, started, "dry_run_ok", None,
                "The cluster accepted the dry run. Nothing was changed.", before=before_data,
            )

        if not self._approvals.mark_used(approval.id):
            return refuse("approval_spent", "The approval was used or expired at this moment.")
        try:
            restarted_at = writer.restart_deployment(approval.namespace, approval.deployment, dry_run=False)
        except KubernetesError as exc:
            logger.warning("The change failed after the approval was spent (%s)", type(exc).__name__)
            return self._finish(
                approval, request, mode, started, "failed", "apply_failed",
                f"The change failed: {exc}. The approval is spent: ask again after looking at the cluster.",
                before=before_data,
            )
        return self._finish(
            approval, request, mode, started, "succeeded", None,
            "The rollout restart was started. Check that the pods become ready (Step 42 does this).",
            restarted_at=restarted_at, before=before_data,
        )