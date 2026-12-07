"""Identify which registered application and environment an event belongs to.

With a registry (the normal case since Module 4) the answer comes from the database: only ACTIVE applications are
identified, so an application that is set inactive stops producing events. Without a registry the old sample data
is used; that is only kept so that older unit tests and tools keep working until they are moved over.
"""

import logging
from dataclasses import dataclass

from app.registry.models import Application
from app.registry.store import RegistryStore
from app.tools.sample_data import SAMPLE_APPLICATIONS

logger = logging.getLogger("opspilot.identification")


@dataclass(frozen=True)
class ApplicationRef:
    """Result of identifying an application. cluster_id and namespace are empty for the old sample data."""

    application_id: str
    environment: str
    cluster_id: str = ""
    namespace: str = ""


def _ref(application: Application) -> ApplicationRef:
    return ApplicationRef(
        application_id=application.id,
        environment=application.environment,
        cluster_id=application.cluster_id,
        namespace=application.namespace,
    )


def identify_application_by_repository(repository: str, registry: RegistryStore | None = None) -> ApplicationRef | None:
    """Find the application registered for a GitHub repository (owner/name).

    If several active applications share the repository (for example staging and production) the event cannot be
    attributed to one of them yet, so None is returned and a warning is logged.

    Raises:
        RegistryStoreError: the registry database failed (only with a registry).
    """
    wanted = repository.strip().lower()
    if registry is not None:
        matches = registry.find_by_repository(wanted)
        if len(matches) == 1:
            return _ref(matches[0])
        if len(matches) > 1:
            logger.warning(
                "A repository belongs to %d active applications (%s); the event is not attributed",
                len(matches),
                ", ".join(application.id for application in matches),
            )
        return None
    for application_id, info in SAMPLE_APPLICATIONS.items():
        if info["repository"].lower() == wanted:
            return ApplicationRef(application_id=application_id, environment=info["environment"])
    return None


def identify_application_by_id(
    application_id: str,
    registry: RegistryStore | None = None,
    cluster_id: str | None = None,
) -> ApplicationRef | None:
    """Find a registered application by its unique ID (for example from a pod or Docker label).

    With a registry only active applications are found. If cluster_id is given, the application must be registered
    in that cluster: a pod with the same label in another cluster is not this application.

    Raises:
        RegistryStoreError: the registry database failed (only with a registry).
    """
    if registry is not None:
        application = registry.get_application(application_id)
        if application is None or not application.active:
            return None
        if cluster_id is not None and application.cluster_id != cluster_id:
            return None
        return _ref(application)
    info = SAMPLE_APPLICATIONS.get(application_id)
    if info is None:
        return None
    return ApplicationRef(application_id=application_id, environment=info["environment"])