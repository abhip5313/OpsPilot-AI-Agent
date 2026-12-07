"""A fake cluster writer for the tests of the executor (no cluster needed)."""

import threading

from app.core.exceptions import KubernetesError, KubernetesForbiddenError, KubernetesNotFoundError
from app.remediation.models import DeploymentSnapshot

STAMP = "2026-12-06T10:00:00+00:00"


class FakeWriter:
    """Records what the executor asks. restart_deployment() calls are (namespace, name, dry_run)."""

    def __init__(
        self,
        *,
        paused: bool = False,
        missing: bool = False,
        forbidden: bool = False,
        dry_run_error: KubernetesError | None = None,
        apply_error: KubernetesError | None = None,
    ) -> None:
        self.paused = paused
        self.missing = missing
        self.forbidden = forbidden
        self.dry_run_error = dry_run_error
        self.apply_error = apply_error
        self.reads: list[tuple[str, str]] = []
        self.calls: list[tuple[str, str, bool]] = []
        self._lock = threading.Lock()

    def read_deployment(self, namespace: str, name: str) -> DeploymentSnapshot:
        with self._lock:
            self.reads.append((namespace, name))
        if self.missing:
            raise KubernetesNotFoundError("deployment was not found")
        if self.forbidden:
            raise KubernetesForbiddenError("Kubernetes denied access to deployment")
        return DeploymentSnapshot(name=name, namespace=namespace, desired_replicas=2, ready_replicas=2, paused=self.paused)

    def restart_deployment(self, namespace: str, name: str, dry_run: bool) -> str:
        with self._lock:
            self.calls.append((namespace, name, dry_run))
        if dry_run and self.dry_run_error is not None:
            raise self.dry_run_error
        if not dry_run and self.apply_error is not None:
            raise self.apply_error
        return STAMP

    @property
    def applied(self) -> int:
        """How many REAL (not dry run) restarts were sent."""
        return sum(1 for _, _, dry_run in self.calls if not dry_run)