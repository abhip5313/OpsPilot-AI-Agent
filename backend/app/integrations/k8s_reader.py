"""Read-only access to a Kubernetes cluster.

Only get / list / logs calls are implemented. There is deliberately no method
that creates, changes, restarts or deletes anything. The cluster-side account
(opspilot-reader) is read-only as well, so this is defence in depth.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import threading
from datetime import datetime
from typing import Any, Protocol

from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from kubernetes.config import ConfigException
from pydantic import TypeAdapter, ValidationError
from urllib3.exceptions import HTTPError

from app.core.exceptions import (
    KubernetesForbiddenError,
    KubernetesNotFoundError,
    KubernetesRequestError,
    KubernetesUnavailableError,
)
from app.core.redact import redact_secrets, sanitize_log_line
from app.integrations.docker_reader import APPLICATION_LABEL, MAX_LOG_TAIL
from app.integrations.docker_reader import _application_id as application_id_from_labels
from app.integrations.k8s_models import (
    ContainerStatusInfo,
    DeploymentInfo,
    K8sEventInfo,
    NamespaceInfo,
    PodInfo,
    PodLogs,
)
from app.tools.read_only import ApplicationId

_APPLICATION_ID = TypeAdapter(ApplicationId)
MAX_REASON_CHARS = 100
MAX_MESSAGE_CHARS = 300
MAX_EVENT_MESSAGE_CHARS = 500


class K8sReader(Protocol):
    """What the rest of OpsPilot may ask of Kubernetes."""

    def list_namespaces(self) -> list[NamespaceInfo]: ...

    def list_pods(self, namespace: str | None = None, application_id: str | None = None) -> list[PodInfo]: ...

    def get_pod(self, namespace: str, name: str) -> PodInfo: ...

    def get_pod_logs(
        self, namespace: str, name: str, tail: int = 100, previous: bool = False, container: str | None = None
    ) -> PodLogs: ...

    def list_deployments(self, namespace: str | None = None) -> list[DeploymentInfo]: ...

    def list_events(self, namespace: str, object_name: str | None = None, limit: int = 50) -> list[K8sEventInfo]: ...


# ---------------------------------------------------------------- conversion helpers


def _attr(obj: Any, *names: str) -> Any:
    """Safely follow attributes; returns None if anything on the way is missing."""
    for name in names:
        if obj is None:
            return None
        obj = getattr(obj, name, None)
    return obj


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _text(value: Any, limit: int) -> str | None:
    """Clip and redact text that comes from the cluster (it is untrusted)."""
    if not value:
        return None
    return redact_secrets(str(value)[:limit])


def _int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value)


def _container_status(status: Any) -> ContainerStatusInfo:
    waiting = _attr(status, "state", "waiting")
    terminated = _attr(status, "state", "terminated")
    running = _attr(status, "state", "running")
    if waiting is not None:
        state, source = "waiting", waiting
    elif terminated is not None:
        state, source = "terminated", terminated
    elif running is not None:
        state, source = "running", None
    else:
        state, source = "unknown", None

    last = _attr(status, "last_state", "terminated")
    exit_code = _attr(last, "exit_code")
    return ContainerStatusInfo(
        name=str(_attr(status, "name") or ""),
        ready=bool(_attr(status, "ready")),
        restart_count=_int(_attr(status, "restart_count")),
        state=state,
        reason=_text(_attr(source, "reason"), MAX_REASON_CHARS),
        message=_text(_attr(source, "message"), MAX_MESSAGE_CHARS),
        last_termination_reason=_text(_attr(last, "reason"), MAX_REASON_CHARS),
        last_exit_code=exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None,
        last_terminated_at=_iso(_attr(last, "finished_at")),
    )


def _pod_summary(pod: Any, containers: list[ContainerStatusInfo]) -> str:
    """Same idea as the STATUS column of kubectl get pods."""
    for container in containers:
        if container.state == "waiting" and container.reason:
            return container.reason
    for container in containers:
        if container.state == "terminated" and container.reason:
            return container.reason
    pod_reason = _attr(pod, "status", "reason")
    if pod_reason:
        return str(pod_reason)[:MAX_REASON_CHARS]
    return str(_attr(pod, "status", "phase") or "Unknown")


def _to_pod(pod: Any) -> PodInfo:
    statuses = _attr(pod, "status", "container_statuses") or []
    containers = [_container_status(s) for s in statuses]
    return PodInfo(
        name=str(_attr(pod, "metadata", "name") or ""),
        namespace=str(_attr(pod, "metadata", "namespace") or ""),
        application_id=application_id_from_labels(_attr(pod, "metadata", "labels")),
        phase=str(_attr(pod, "status", "phase") or "Unknown"),
        status_summary=_pod_summary(pod, containers),
        ready=bool(containers) and all(c.ready for c in containers),
        restart_count=sum(c.restart_count for c in containers),
        node=_attr(pod, "spec", "node_name"),
        created_at=_iso(_attr(pod, "metadata", "creation_timestamp")),
        containers=containers,
    )


def _to_deployment(deployment: Any) -> DeploymentInfo:
    desired = _int(_attr(deployment, "spec", "replicas"))
    ready = _int(_attr(deployment, "status", "ready_replicas"))
    unavailable = _int(_attr(deployment, "status", "unavailable_replicas"))
    conditions = [
        f"{_attr(c, 'type')}={_attr(c, 'status')}" for c in (_attr(deployment, "status", "conditions") or [])
    ]
    return DeploymentInfo(
        name=str(_attr(deployment, "metadata", "name") or ""),
        namespace=str(_attr(deployment, "metadata", "namespace") or ""),
        application_id=application_id_from_labels(_attr(deployment, "metadata", "labels")),
        desired_replicas=desired,
        ready_replicas=ready,
        updated_replicas=_int(_attr(deployment, "status", "updated_replicas")),
        available_replicas=_int(_attr(deployment, "status", "available_replicas")),
        unavailable_replicas=unavailable,
        healthy=ready >= desired and unavailable == 0,
        conditions=conditions,
    )


def _to_event(event: Any) -> K8sEventInfo:
    created = _attr(event, "metadata", "creation_timestamp")
    last_seen = _attr(event, "last_timestamp") or _attr(event, "event_time") or created
    first_seen = _attr(event, "first_timestamp") or _attr(event, "event_time") or created
    return K8sEventInfo(
        type=str(_attr(event, "type") or ""),
        reason=str(_attr(event, "reason") or "")[:MAX_REASON_CHARS],
        message=_text(_attr(event, "message"), MAX_EVENT_MESSAGE_CHARS) or "",
        object_kind=str(_attr(event, "involved_object", "kind") or ""),
        object_name=str(_attr(event, "involved_object", "name") or ""),
        count=_int(_attr(event, "count")) or 1,
        first_seen=_iso(first_seen),
        last_seen=_iso(last_seen),
    )


def _validated_application_id(value: str) -> str:
    try:
        return _APPLICATION_ID.validate_python(value)
    except ValidationError as exc:
        raise KubernetesRequestError("Invalid application id") from exc


# ---------------------------------------------------------------- the reader


class KubernetesSdkReader:
    """K8sReader backed by the official Kubernetes Python client.

    The kubeconfig is loaded lazily on first use, so the API starts fine even
    when the cluster is down.
    """

    def __init__(
        self,
        config_path: str | None = None,
        context: str | None = None,
        timeout_seconds: int = 10,
        api_factory: Callable[[], tuple[Any, Any]] | None = None,
    ) -> None:
        self._config_path = config_path
        self._context = context
        self._timeout = timeout_seconds
        self._api_factory = api_factory or self._default_api_factory
        self._apis: tuple[Any, Any] | None = None
        self._apis_lock = threading.Lock()  # several event threads read with this reader at the same time (Step 43)

    def _default_api_factory(self) -> tuple[Any, Any]:
        api_client = config.new_client_from_config(config_file=self._config_path, context=self._context)
        return client.CoreV1Api(api_client), client.AppsV1Api(api_client)

    def _api_pair(self) -> tuple[Any, Any]:
        with self._apis_lock:
            if self._apis is None:
                self._apis = self._api_factory()
            return self._apis

    def _reset_apis(self) -> None:
        with self._apis_lock:
            self._apis = None

    def _core(self) -> Any:
        return self._api_pair()[0]

    def _apps(self) -> Any:
        return self._api_pair()[1]

    @contextmanager
    def _errors(self, what: str = "resource") -> Iterator[None]:
        """Translate Kubernetes client errors into OpsPilot errors."""
        try:
            yield
        except ApiException as exc:
            if exc.status == 404:
                raise KubernetesNotFoundError(what) from exc
            if exc.status in (401, 403):
                raise KubernetesForbiddenError(f"Kubernetes denied access to {what}") from exc
            if exc.status == 400:
                raise KubernetesRequestError(f"Kubernetes rejected the request for {what}") from exc
            self._reset_apis()
            raise KubernetesUnavailableError(f"Kubernetes API error {exc.status}") from exc
        except (ConfigException, HTTPError, OSError) as exc:
            self._reset_apis()  # reload the kubeconfig next time (the cluster port may have changed)
            raise KubernetesUnavailableError(f"Kubernetes request failed: {type(exc).__name__}") from exc

    def list_namespaces(self) -> list[NamespaceInfo]:
        with self._errors("namespaces"):
            result = self._core().list_namespace(_request_timeout=self._timeout)
            items = result.items or []
        namespaces = [
            NamespaceInfo(
                name=str(_attr(n, "metadata", "name") or ""),
                status=str(_attr(n, "status", "phase") or "Unknown"),
            )
            for n in items
        ]
        return sorted(namespaces, key=lambda n: n.name)

    def list_pods(self, namespace: str | None = None, application_id: str | None = None) -> list[PodInfo]:
        selector = None
        if application_id is not None:
            selector = f"{APPLICATION_LABEL}={_validated_application_id(application_id)}"
        with self._errors("pods"):
            core = self._core()
            if namespace:
                result = core.list_namespaced_pod(namespace, label_selector=selector, _request_timeout=self._timeout)
            else:
                result = core.list_pod_for_all_namespaces(label_selector=selector, _request_timeout=self._timeout)
            pods = [_to_pod(p) for p in (result.items or [])]
        return sorted(pods, key=lambda p: (p.namespace, p.name))

    def get_pod(self, namespace: str, name: str) -> PodInfo:
        with self._errors(f"pod {name}"):
            pod = self._core().read_namespaced_pod(name, namespace, _request_timeout=self._timeout)
            return _to_pod(pod)

    def get_pod_logs(
        self, namespace: str, name: str, tail: int = 100, previous: bool = False, container: str | None = None
    ) -> PodLogs:
        safe_tail = max(1, min(tail, MAX_LOG_TAIL))
        with self._errors(f"pod {name}"):
            raw = self._core().read_namespaced_pod_log(
                name,
                namespace,
                container=container,
                tail_lines=safe_tail,
                previous=previous,
                timestamps=True,
                _request_timeout=self._timeout,
            )
        text = raw if isinstance(raw, str) else str(raw)
        lines = [sanitize_log_line(line) for line in text.splitlines()]
        return PodLogs(
            namespace=namespace, pod=name, container=container, previous=previous, tail=safe_tail, lines=lines
        )

    def list_deployments(self, namespace: str | None = None) -> list[DeploymentInfo]:
        with self._errors("deployments"):
            apps = self._apps()
            if namespace:
                result = apps.list_namespaced_deployment(namespace, _request_timeout=self._timeout)
            else:
                result = apps.list_deployment_for_all_namespaces(_request_timeout=self._timeout)
            deployments = [_to_deployment(d) for d in (result.items or [])]
        return sorted(deployments, key=lambda d: (d.namespace, d.name))

    def list_events(self, namespace: str, object_name: str | None = None, limit: int = 50) -> list[K8sEventInfo]:
        selector = f"involvedObject.name={object_name}" if object_name else None
        with self._errors("events"):
            result = self._core().list_namespaced_event(
                namespace, field_selector=selector, _request_timeout=self._timeout
            )
            events = [_to_event(e) for e in (result.items or [])]
        events.sort(key=lambda e: e.last_seen or "", reverse=True)
        return events[: max(1, limit)]

def to_pod_info(pod: Any) -> PodInfo:
    """Convert a raw Kubernetes pod object into PodInfo (shared with the event collector)."""
    return _to_pod(pod)
