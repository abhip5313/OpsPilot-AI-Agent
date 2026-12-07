"""The incident engine: turns problem events into incidents.

For every event from the queue: classify it (detection.py), check that its application is registered and active,
then record it in the open incident of that application and environment, or open a new one (correlation, in
the incident store). Failures are NOT caught here: the event worker retries the event and, after the last attempt,
moves it to the dead list. Recording is idempotent per event id, so a retry never adds an event twice.
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from app.core.audit import audit_event
from app.events.models import OpsEvent
from app.incidents.background import InlineRunner, JobRunner
from app.incidents.detection import classify_event
from app.incidents.severity import SeverityDecision, refine_severity
from app.incidents.models import IncidentTrigger, RecordedEvent
from app.incidents.store import IncidentStore
from app.integrations.loki_logs import NAMESPACE_PATTERN
from app.registry.models import Application
from app.registry.store import RegistryStore

_NAMESPACE = re.compile(NAMESPACE_PATTERN)
logger = logging.getLogger("opspilot.incidents")

Action = Literal["ignored", "opened", "correlated", "duplicate"]


@dataclass(frozen=True)
class EngineOutcome:
    """What the engine did with one event."""

    action: Action
    incident_id: str | None = None
    reason: str | None = None


def _namespace(event: OpsEvent, application: Application) -> str:
    """The namespace from the event if it is valid, otherwise the one registered for the application."""
    candidate = event.data.get("namespace")
    if isinstance(candidate, str) and _NAMESPACE.fullmatch(candidate):
        return candidate
    return application.namespace


class AutoAnalyzer(Protocol):
    """What the engine needs from the root cause analysis (see app/incidents/rca.py)."""

    def analyze_automatically(self, incident_id: str) -> object: ...


class AlertSink(Protocol):
    """What the engine needs from the alerts (see app/alerts/service.py)."""

    def notify(self, recorded: RecordedEvent) -> object: ...


class IncidentEngine:
    """Creates and correlates incidents from events."""

    def __init__(
        self,
        store: IncidentStore,
        registry: RegistryStore,
        window_seconds: int = 900,
        analyzer: AutoAnalyzer | None = None,
        alerts: AlertSink | None = None,
        severity_policy: bool = True,
        runner: JobRunner | None = None,
    ) -> None:
        self._store = store
        self._registry = registry
        self._window_seconds = window_seconds
        self._analyzer = analyzer
        self._alerts = alerts
        self._severity_policy = severity_policy
        self._runner: JobRunner = runner if runner is not None else InlineRunner()

    def handle(self, event: OpsEvent) -> EngineOutcome:
        """Process one event.

        Raises:
            IncidentStoreError, RegistryStoreError: a database failed (the worker retries the event).
        """
        classification = classify_event(event)
        if classification is None:
            return EngineOutcome("ignored", reason="not_a_problem")

        application = self._registry.get_application(event.application_id)
        if application is None or not application.active:
            audit_event(
                "incident_event_ignored",
                event_id=event.event_id,
                application_id=event.application_id,
                reason="application_not_active",
            )
            return EngineOutcome("ignored", reason="application_not_active")

        if self._severity_policy:
            decision = refine_severity(
                classification.severity, application.environment, event.data.get("restart_count")
            )
        else:
            decision = SeverityDecision(classification.severity, classification.severity, ())
        trigger = IncidentTrigger(
            event_id=event.event_id,
            event_type=event.event_type,
            source=event.source.value,
            application_id=event.application_id,
            environment=application.environment,  # the registry decides, not the event
            namespace=_namespace(event, application),
            signature_id=classification.signature_id,
            cause_rank=classification.cause_rank,
            severity=decision.severity,
            title=classification.title,
            finding=classification.finding,
        )
        recorded = self._store.record_event(trigger, self._window_seconds)
        incident = recorded.incident

        if recorded.duplicate:
            audit_event("incident_event_duplicate", event_id=event.event_id, incident_id=incident.id)
            return EngineOutcome("duplicate", incident.id)

        action: Action = "opened" if recorded.created else "correlated"
        audit_event(
            "incident_opened" if recorded.created else "incident_correlated",
            incident_id=incident.id,
            event_id=event.event_id,
            event_type=event.event_type,
            application_id=incident.application_id,
            environment=incident.environment,
            severity=incident.severity,
            signature=classification.signature_id,
            events=recorded.event_count,
            severity_reasons=",".join(decision.reasons),
        )
        if self._alerts is not None or (self._analyzer is not None and (recorded.created or recorded.new_problem)):
            # The event is recorded. The alert and the analysis are slow, so they run as ONE job per event (alert first)
            # in the runner, and jobs of the same incident never run together. They never raise.
            self._runner.submit(lambda: self._follow_up(recorded), key=incident.id)
        return EngineOutcome(action, incident.id)

    def _follow_up(self, recorded: RecordedEvent) -> None:
        """The alert and then the automatic analysis of a recorded event. Each failure is logged and isolated."""
        incident = recorded.incident
        if self._alerts is not None:
            try:
                self._alerts.notify(recorded)
            except Exception as exc:  # noqa: BLE001 - the event is recorded; an alert problem must not retry it
                logger.warning("Alert failed (%s)", type(exc).__name__)
        if self._analyzer is not None and (recorded.created or recorded.new_problem):
            try:
                self._analyzer.analyze_automatically(incident.id)
            except Exception as exc:  # noqa: BLE001 - the event is recorded; an analysis problem must not retry it
                logger.warning("Automatic analysis failed (%s)", type(exc).__name__)


def make_incident_handler(engine: IncidentEngine) -> Callable[[OpsEvent], None]:
    """An event handler for EventWorker. Errors are not caught, so the worker retries the event."""

    def handler(event: OpsEvent) -> None:
        engine.handle(event)

    return handler