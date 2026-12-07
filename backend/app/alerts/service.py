"""Decides when an incident needs an alert and sends it.

An alert is raised when
- a new incident opens, or
- an open incident gets a higher severity,
and the severity is at least min_severity. The same alert (incident, kind, severity) is never raised twice, so an
event that is processed again never alerts again. A channel that fails is recorded as failed in the alert and never
stops the other channels. The alert is sent BEFORE the (slower) root cause analysis starts.
"""

import logging
from collections.abc import Sequence

from app.alerts.models import Alert, AlertKind, NewAlert
from app.alerts.notifiers import Notifier
from app.alerts.store import AlertStore
from app.core.exceptions import AlertStoreError
from app.incidents.models import RecordedEvent, Severity
from app.incidents.severity import LEVELS

logger = logging.getLogger("opspilot.alerts")


class AlertService:
    """Raises alerts for incidents."""

    def __init__(self, store: AlertStore, notifiers: Sequence[Notifier], min_severity: Severity = "high") -> None:
        self._store = store
        self._notifiers = list(notifiers)
        self._min_rank = LEVELS.index(min_severity)

    def notify(self, recorded: RecordedEvent) -> Alert | None:
        """The alert that was raised for a recorded event, or None if none was needed.

        Raises:
            AlertStoreError: the alert database failed (the engine logs it and goes on).
        """
        if recorded.duplicate:
            return None
        incident = recorded.incident
        kind: AlertKind
        if recorded.created:
            kind = "incident_opened"
        elif recorded.severity_raised:
            kind = "severity_raised"
        else:
            return None
        if incident.severity not in LEVELS or LEVELS.index(incident.severity) < self._min_rank:  # type: ignore[arg-type]
            return None

        where = f"{incident.application_id} ({incident.environment})"
        if kind == "incident_opened":
            message = f"A new {incident.severity} incident was opened for {where}. {incident.summary}"
        else:
            message = (
                f"The severity of the open incident for {where} was raised from "
                f"{recorded.previous_severity or 'a lower level'} to {incident.severity}. Latest problem: {incident.title}."
            )
        message = f"{message} Incident: {incident.id}"

        saved = self._store.save(
            NewAlert(
                incident_id=incident.id,
                application_id=incident.application_id,
                environment=incident.environment,
                severity=incident.severity,  # type: ignore[arg-type]
                kind=kind,
                title=incident.title[:200],
                message=message[:1000],
            )
        )
        if saved is None:
            return None

        delivery: dict[str, str] = {}
        for notifier in self._notifiers:
            try:
                notifier.send(saved)
                delivery[notifier.name] = "sent"
            except Exception as exc:  # noqa: BLE001 - one broken channel must not stop the others
                delivery[notifier.name] = "failed"
                logger.warning("Alert channel %s failed (%s)", notifier.name, type(exc).__name__)
        try:
            self._store.set_delivery(saved.id, delivery)
        except AlertStoreError:
            logger.warning("The delivery of an alert could not be saved")
        return saved.model_copy(update={"delivery": delivery})