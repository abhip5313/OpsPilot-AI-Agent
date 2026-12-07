"""Alert endpoints: read the alerts and acknowledge them.

Acknowledging only marks OpsPilot's own alert record as seen. It never touches the monitored infrastructure.
There is still no authentication (planned for Module 5): keep the server on localhost.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from app.alerts.models import ALERT_ID_PATTERN, Alert, AlertPage, AlertStatus
from app.api.deps import AlertStoreDep
from app.core.audit import audit_event
from app.core.exceptions import AlertStoreError
from app.incidents.models import INCIDENT_ID_PATTERN, Severity

router = APIRouter(prefix="/api/v1/alerts", tags=["alerts"])

AlertId = Annotated[str, Path(pattern=ALERT_ID_PATTERN)]


@contextmanager
def _http_errors() -> Iterator[None]:
    """Turn store errors into HTTP errors (database details stay in the server log)."""
    try:
        yield
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid alert request") from exc
    except AlertStoreError as exc:
        raise HTTPException(status_code=503, detail="The alert database is not available") from exc


@router.get("", response_model=AlertPage)
def list_alerts(
    store: AlertStoreDep,
    status: AlertStatus | None = None,
    severity: Severity | None = None,
    incident_id: Annotated[str | None, Query(pattern=INCIDENT_ID_PATTERN)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AlertPage:
    """Alerts, newest first. Filter by status (new, acknowledged), severity or incident."""
    with _http_errors():
        return store.list_alerts(status, severity, incident_id, limit, offset)


@router.get("/{alert_id}", response_model=Alert)
def get_alert(alert_id: AlertId, store: AlertStoreDep) -> Alert:
    """One alert."""
    with _http_errors():
        alert = store.get(alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return alert


@router.post("/{alert_id}/acknowledge", response_model=Alert)
def acknowledge_alert(alert_id: AlertId, store: AlertStoreDep) -> Alert:
    """Mark an alert as seen. Doing it again changes nothing."""
    with _http_errors():
        alert = store.acknowledge(alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    audit_event("alert_acknowledged", alert_id=alert.id, incident_id=alert.incident_id)
    return alert