"""Registry endpoints: register and read clusters and applications.

They only touch OpsPilot's own registry, never the monitored infrastructure. A cluster holds only the NAME of
a kubeconfig (credentials_ref), never a path or a secret. Applications are never deleted: set active to false.
There is still no authentication (planned for Module 5): keep the server on localhost.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from app.api.deps import ClusterReadersDep, RegistryStoreDep
from app.core.audit import audit_event
from app.core.exceptions import ClusterNotConfiguredError, KubernetesError, RegistryStoreError
from app.events.models import Environment
from app.registry.models import (
    ID_PATTERN,
    Application,
    ApplicationCreate,
    ApplicationPage,
    ApplicationUpdate,
    Cluster,
    ClusterCreate,
    ClusterStatus,
)
from app.registry.store import RegistryConflictError, RegistryRuleError

clusters_router = APIRouter(prefix="/api/v1/clusters", tags=["registry"])
applications_router = APIRouter(prefix="/api/v1/applications", tags=["registry"])

RegistryId = Annotated[str, Path(pattern=ID_PATTERN)]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn store errors into HTTP errors (database details stay in the server log)."""
    try:
        yield
    except RegistryConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RegistryRuleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid registry request") from exc
    except RegistryStoreError as exc:
        raise HTTPException(status_code=503, detail="The registry database is not available") from exc


# ---- clusters ----


@clusters_router.post("", response_model=Cluster, status_code=201)
def create_cluster(body: ClusterCreate, store: RegistryStoreDep) -> Cluster:
    """Register a cluster."""
    with _http_errors():
        cluster = store.create_cluster(body)
    audit_event("cluster_registered", cluster_id=cluster.id, kind=cluster.kind)
    return cluster


@clusters_router.get("", response_model=list[Cluster])
def list_clusters(store: RegistryStoreDep) -> list[Cluster]:
    """All registered clusters."""
    with _http_errors():
        return store.list_clusters()


@clusters_router.get("/{cluster_id}", response_model=Cluster)
def get_cluster(cluster_id: RegistryId, store: RegistryStoreDep) -> Cluster:
    """One cluster."""
    with _http_errors():
        cluster = store.get_cluster(cluster_id)
    if cluster is None:
        raise HTTPException(status_code=404, detail="Cluster not found")
    return cluster


@clusters_router.get("/{cluster_id}/status", response_model=ClusterStatus)
def get_cluster_status(cluster_id: RegistryId, store: RegistryStoreDep, readers: ClusterReadersDep) -> ClusterStatus:
    """Can OpsPilot reach this cluster with its read-only kubeconfig? Nothing is changed."""
    with _http_errors():
        cluster = store.get_cluster(cluster_id)
    if cluster is None:
        raise HTTPException(status_code=404, detail="Cluster not found")
    reachable = False
    namespaces: int | None = None
    detail: str | None = None
    try:
        with _http_errors():
            reader = readers.for_cluster(cluster_id)
        namespaces = len(reader.list_namespaces())
        reachable = True
    except ClusterNotConfiguredError:
        detail = "No kubeconfig is configured for this cluster on the server"
    except KubernetesError:
        detail = "The cluster cannot be reached or refused the read-only account"
    audit_event("cluster_status_read", cluster_id=cluster_id, reachable=reachable)
    return ClusterStatus(cluster_id=cluster_id, reachable=reachable, namespaces=namespaces, detail=detail)


# ---- applications ----


@applications_router.post("", response_model=Application, status_code=201)
def register_application(body: ApplicationCreate, store: RegistryStoreDep) -> Application:
    """Register an application. Its cluster must be registered first."""
    with _http_errors():
        application = store.create_application(body)
    audit_event(
        "application_registered",
        application_id=application.id,
        environment=application.environment,
        cluster_id=application.cluster_id,
    )
    return application


@applications_router.get("", response_model=ApplicationPage)
def list_applications(
    store: RegistryStoreDep,
    environment: Environment | None = None,
    cluster_id: Annotated[str | None, Query(pattern=ID_PATTERN)] = None,
    active_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ApplicationPage:
    """Registered applications ordered by id, with optional filters."""
    with _http_errors():
        return store.list_applications(environment, cluster_id, active_only, limit, offset)


@applications_router.get("/{application_id}", response_model=Application)
def get_application(application_id: RegistryId, store: RegistryStoreDep) -> Application:
    """One application."""
    with _http_errors():
        application = store.get_application(application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application


@applications_router.patch("/{application_id}", response_model=Application)
def update_application(application_id: RegistryId, body: ApplicationUpdate, store: RegistryStoreDep) -> Application:
    """Change the fields you send. Set active to false to stop watching an application."""
    with _http_errors():
        application = store.update_application(application_id, body)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    audit_event(
        "application_updated",
        application_id=application.id,
        fields=sorted(body.model_fields_set),
        active=application.active,
    )
    return application