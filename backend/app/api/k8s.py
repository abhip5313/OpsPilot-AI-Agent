"""Read-only Kubernetes endpoints."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from app.api.deps import K8sReaderDep
from app.core.audit import audit_event
from app.core.exceptions import (
    KubernetesForbiddenError,
    KubernetesNotFoundError,
    KubernetesRequestError,
    KubernetesUnavailableError,
)
from app.integrations.docker_reader import MAX_LOG_TAIL
from app.integrations.k8s_models import (
    DeploymentInfo,
    K8sEventInfo,
    NamespaceInfo,
    PodInfo,
    PodLogs,
)

router = APIRouter(prefix="/api/v1/k8s", tags=["kubernetes"])

# Kubernetes object names (DNS-1123): lowercase letters, digits, '-' and '.'
DNS_NAME = r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$"
CONTAINER_NAME = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"
APPLICATION_NAME = r"^[a-z0-9][a-z0-9-]{0,63}$"

NamespacePath = Annotated[str, Path(pattern=DNS_NAME)]
PodPath = Annotated[str, Path(pattern=DNS_NAME)]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn Kubernetes integration errors into HTTP errors."""
    try:
        yield
    except KubernetesNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Not found in the cluster") from exc
    except KubernetesForbiddenError as exc:
        raise HTTPException(
            status_code=502, detail="Kubernetes denied the request (check the OpsPilot reader permissions)"
        ) from exc
    except KubernetesRequestError as exc:
        raise HTTPException(
            status_code=400,
            detail="Kubernetes rejected the request (for example: no previous container logs, "
            "or the pod has several containers so pass ?container=)",
        ) from exc
    except KubernetesUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Kubernetes is not available") from exc


@router.get("/namespaces", response_model=list[NamespaceInfo])
def list_namespaces(reader: K8sReaderDep) -> list[NamespaceInfo]:
    """List namespaces."""
    with _http_errors():
        return reader.list_namespaces()


@router.get("/pods", response_model=list[PodInfo])
def list_pods(
    reader: K8sReaderDep,
    namespace: Annotated[str | None, Query(pattern=DNS_NAME)] = None,
    application: Annotated[str | None, Query(pattern=APPLICATION_NAME)] = None,
) -> list[PodInfo]:
    """List pods, optionally for one namespace and/or one OpsPilot application."""
    with _http_errors():
        return reader.list_pods(namespace=namespace, application_id=application)


@router.get("/namespaces/{namespace}/pods/{pod}", response_model=PodInfo)
def get_pod(namespace: NamespacePath, pod: PodPath, reader: K8sReaderDep) -> PodInfo:
    """Return status, restarts and termination details of one pod."""
    with _http_errors():
        return reader.get_pod(namespace, pod)


@router.get("/namespaces/{namespace}/pods/{pod}/logs", response_model=PodLogs)
def get_pod_logs(
    namespace: NamespacePath,
    pod: PodPath,
    reader: K8sReaderDep,
    tail: Annotated[int, Query(ge=1, le=MAX_LOG_TAIL)] = 100,
    previous: bool = False,
    container: Annotated[str | None, Query(pattern=CONTAINER_NAME)] = None,
) -> PodLogs:
    """Return recent logs (secrets redacted). Use ?previous=true for the crashed container."""
    with _http_errors():
        logs = reader.get_pod_logs(namespace, pod, tail=tail, previous=previous, container=container)
    audit_event("k8s_logs_read", namespace=namespace, pod=pod, tail=tail, previous=previous)
    return logs


@router.get("/deployments", response_model=list[DeploymentInfo])
def list_deployments(
    reader: K8sReaderDep,
    namespace: Annotated[str | None, Query(pattern=DNS_NAME)] = None,
) -> list[DeploymentInfo]:
    """List deployments with replica health."""
    with _http_errors():
        return reader.list_deployments(namespace=namespace)


@router.get("/namespaces/{namespace}/events", response_model=list[K8sEventInfo])
def list_events(
    namespace: NamespacePath,
    reader: K8sReaderDep,
    object_name: Annotated[str | None, Query(alias="object", pattern=DNS_NAME)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[K8sEventInfo]:
    """List recent events of a namespace, newest first. Use ?object=<pod name> to narrow."""
    with _http_errors():
        return reader.list_events(namespace, object_name=object_name, limit=limit)