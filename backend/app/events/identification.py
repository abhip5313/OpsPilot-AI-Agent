"""Identify which registered application and environment an event belongs to."""

from dataclasses import dataclass

from app.tools.sample_data import SAMPLE_APPLICATIONS


@dataclass(frozen=True)
class ApplicationRef:
    """Result of identifying an application."""

    application_id: str
    environment: str


def identify_application_by_repository(repository: str) -> ApplicationRef | None:
    """Find the application registered for a GitHub repository (owner/name).

    Uses the sample registry for now; Module 4 replaces it with a database.
    """
    wanted = repository.strip().lower()
    for application_id, info in SAMPLE_APPLICATIONS.items():
        if info["repository"].lower() == wanted:
            return ApplicationRef(application_id=application_id, environment=info["environment"])
    return None
