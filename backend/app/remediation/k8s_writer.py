"""The write access to Kubernetes. It can do ONE thing: restart one Deployment (and read it first).

A rollout restart is what `kubectl rollout restart` does: it sets the annotation kubectl.kubernetes.io/restartedAt on
the pod template, so Kubernetes replaces the pods one by one. Nothing is deleted. The same patch can be sent as a
server-side dry run (dry_run="All"): the cluster validates it with the real rules and the real permissions of the
account, and changes nothing.

There is no method that creates, deletes, scales or edits anything else. The cluster-side account is limited the same
way (k8s/30-opspilot-executor-rbac.yaml): get and patch on Deployments, in the allowed namespaces only.
"""

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Protocol

from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from kubernetes.config import ConfigException
from urllib3.exceptions import HTTPError

from app.core.exceptions import (
    KubernetesForbiddenError,
    KubernetesNotFoundError,
    KubernetesRequestError,
    KubernetesUnavailableError,
)
from app.remediation.models import DeploymentSnapshot

RESTART_ANNOTATION = "kubectl.kubernetes.io/restartedAt"
FIELD_MANAGER = "opspilot-executor"
_NAME = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")


class K8sWriter(Protocol):
    """What the executor needs from a cluster."""

    def read_deployment(self, namespace: str, name: str) -> DeploymentSnapshot: ...

    def restart_deployment(self, namespace: str, name: str, dry_run: bool) -> str: ...


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _now() -> datetime:
    return datetime.now(timezone.utc)


class KubernetesSdkWriter:
    """K8sWriter backed by the official Kubernetes Python client. The kubeconfig is loaded on first use."""

    def __init__(
        self,
        config_path: str,
        timeout_seconds: int = 10,
        api_factory: Callable[[], Any] | None = None,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self._config_path = config_path
        self._timeout = timeout_seconds
        self._api_factory = api_factory or self._default_api_factory
        self._clock = clock
        self._api: Any | None = None

    def _default_api_factory(self) -> Any:
        return client.AppsV1Api(config.new_client_from_config(config_file=self._config_path))

    def _apps(self) -> Any:
        if self._api is None:
            self._api = self._api_factory()
        return self._api

    @contextmanager
    def _errors(self, what: str) -> Iterator[None]:
        """Translate Kubernetes client errors into OpsPilot errors. Messages never carry the kubeconfig or a token."""
        try:
            yield
        except ApiException as exc:
            if exc.status == 404:
                raise KubernetesNotFoundError(f"{what} was not found") from exc
            if exc.status in (401, 403):
                raise KubernetesForbiddenError(f"Kubernetes denied access to {what}") from exc
            if exc.status in (400, 422):
                raise KubernetesRequestError(f"Kubernetes rejected the request for {what}") from exc
            self._api = None
            raise KubernetesUnavailableError(f"Kubernetes API error {exc.status}") from exc
        except (ConfigException, HTTPError, OSError) as exc:
            self._api = None  # reload the kubeconfig next time
            raise KubernetesUnavailableError(f"Kubernetes request failed: {type(exc).__name__}") from exc

    @staticmethod
    def _check_names(namespace: str, name: str) -> None:
        if not _NAME.fullmatch(namespace) or not _NAME.fullmatch(name):
            raise KubernetesRequestError("The namespace or the Deployment name is not a valid Kubernetes name")

    def read_deployment(self, namespace: str, name: str) -> DeploymentSnapshot:
        """Raises KubernetesNotFoundError, KubernetesForbiddenError, KubernetesRequestError or KubernetesUnavailableError."""
        self._check_names(namespace, name)
        with self._errors(f"deployment {name}"):
            deployment = self._apps().read_namespaced_deployment(name, namespace, _request_timeout=self._timeout)
            spec = getattr(deployment, "spec", None)
            status = getattr(deployment, "status", None)
            replicas = getattr(spec, "replicas", None)
            return DeploymentSnapshot(
                name=name,
                namespace=namespace,
                desired_replicas=_int(replicas) if replicas is not None else 1,  # Kubernetes default
                ready_replicas=_int(getattr(status, "ready_replicas", None)),
                paused=bool(getattr(spec, "paused", None)),
            )

    def restart_deployment(self, namespace: str, name: str, dry_run: bool) -> str:
        """Restart the pods of one Deployment, or only check that it would work (dry_run). Returns the time stamp that was set."""
        self._check_names(namespace, name)
        stamp = self._clock().isoformat()
        body = {"spec": {"template": {"metadata": {"annotations": {RESTART_ANNOTATION: stamp}}}}}
        options: dict[str, Any] = {
            "field_manager": FIELD_MANAGER,
            "_content_type": "application/strategic-merge-patch+json",
            "_request_timeout": self._timeout,
        }
        if dry_run:
            options["dry_run"] = "All"
        with self._errors(f"deployment {name}"):
            self._apps().patch_namespaced_deployment(name, namespace, body, **options)
        return stamp