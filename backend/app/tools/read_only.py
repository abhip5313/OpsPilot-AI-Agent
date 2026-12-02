"""Read-only tools the agent is allowed to call.

Every tool validates its input with Pydantic and never changes anything.
"""

import json
from datetime import datetime, timezone
from typing import Annotated

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field, StringConstraints

from app.tools.sample_data import SAMPLE_APPLICATIONS, SAMPLE_LOGS, SAMPLE_POD_STATUS

ApplicationId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,40}$")]


class ApplicationIdInput(BaseModel):
    """Input for tools that work on one registered application."""

    application_id: ApplicationId = Field(
        description="Unique application ID, lowercase letters, digits and hyphens, e.g. 'demo-api'."
    )


class RecentLogsInput(ApplicationIdInput):
    """Input for the log tool."""

    lines: int = Field(default=20, ge=1, le=200, description="Number of most recent log lines (1-200).")


def _not_found(application_id: str) -> str:
    return json.dumps({"error": f"application '{application_id}' is not registered"})


@tool("get_current_time")
def get_current_time() -> str:
    """Return the current date and time in UTC (ISO 8601)."""
    return datetime.now(timezone.utc).isoformat()


@tool("get_application_info", args_schema=ApplicationIdInput)
def get_application_info(application_id: str) -> str:
    """Get registration details of an application: environment, cluster, namespace, repository."""
    info = SAMPLE_APPLICATIONS.get(application_id)
    if info is None:
        return _not_found(application_id)
    return json.dumps({"application_id": application_id, **info})


@tool("get_pod_status", args_schema=ApplicationIdInput)
def get_pod_status(application_id: str) -> str:
    """Get the Kubernetes pod status of an application: phase, restarts, last termination reason."""
    status = SAMPLE_POD_STATUS.get(application_id)
    if status is None:
        return _not_found(application_id)
    return json.dumps({"application_id": application_id, **status})


@tool("get_recent_logs", args_schema=RecentLogsInput)
def get_recent_logs(application_id: str, lines: int = 20) -> str:
    """Get the most recent application log lines (read-only)."""
    logs = SAMPLE_LOGS.get(application_id)
    if logs is None:
        return _not_found(application_id)
    return "\n".join(logs[-lines:])


def get_read_only_tools() -> list[BaseTool]:
    """Return the allowlist of tools the agent may use."""
    return [get_current_time, get_application_info, get_pod_status, get_recent_logs]
