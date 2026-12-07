"""Root cause analysis of an incident: read the evidence, rank the causes, keep the result with the incident.

The analysis is the same evidence-based diagnosis as GET /api/v1/diagnosis (pod status, events, metrics, logs, guides,
similar incidents, operator notes), run for the application, namespace and cluster of the incident. Nothing is
changed in any cluster: the plan inside only proposes (a person approves it in Step 40, and only allowlisted actions
are ever executed in Step 41).

Rules:
- Every analysis is kept (table incident_analyses). A failed one is kept too, with the reason, so you can see why.
- The root cause text is written to the incident only if the incident has none: a person's text is never replaced.
- The automatic analysis is limited: at most one per min_interval_seconds and max_auto per incident. It never raises:
  the event that opened the incident is already recorded and must not be retried because of an analysis problem.
- The incident itself is removed from its own list of similar incidents.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Literal

from app.analysis.pipeline import diagnose_application
from app.core.audit import audit_event
from app.core.exceptions import ClusterNotConfiguredError
from app.incidents.models import IncidentAnalysis, NewAnalysis
from app.incidents.store import IncidentStore
from app.integrations.cluster_readers import ClusterReaders
from app.integrations.loki_reader import LokiReader
from app.integrations.prometheus_reader import PrometheusReader
from app.memory.notes import NoteStore
from app.rag.service import KnowledgeService
from app.registry.store import RegistryStore

logger = logging.getLogger("opspilot.rca")

Trigger = Literal["auto", "manual"]
MAX_ROOT_CAUSE_CHARS = 2000


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class IncidentAnalyzer:
    """Runs and keeps root cause analyses of incidents."""

    def __init__(
        self,
        store: IncidentStore,
        registry: RegistryStore,
        cluster_readers: ClusterReaders,
        prometheus: PrometheusReader,
        loki: LokiReader,
        knowledge: KnowledgeService | None = None,
        notes: NoteStore | None = None,
        since_minutes: int = 30,
        min_interval_seconds: int = 60,
        max_auto: int = 20,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._store = store
        self._registry = registry
        self._readers = cluster_readers
        self._prometheus = prometheus
        self._loki = loki
        self._knowledge = knowledge
        self._notes = notes
        self._since_seconds = since_minutes * 60
        self._min_interval = min_interval_seconds
        self._max_auto = max_auto
        self._clock = clock

    def analyze(self, incident_id: str, trigger: Trigger = "manual") -> IncidentAnalysis | None:
        """Analyse an incident now and keep the result. None if the incident does not exist.

        A problem with the analysis itself (the application or its cluster is not set up, the evidence cannot be read)
        is kept as an analysis with status failed or no_data.

        Raises:
            IncidentStoreError, RegistryStoreError: a database failed.
        """
        incident = self._store.get(incident_id)
        if incident is None:
            return None

        application = self._registry.get_application(incident.application_id)
        if application is None:
            return self._keep(incident_id, trigger, self._failed(trigger, "The application is not registered", "application_not_registered"))

        namespace = incident.namespace or application.namespace
        try:
            k8s = self._readers.for_cluster(application.cluster_id)
            diagnosis = diagnose_application(
                k8s,
                self._prometheus,
                self._loki,
                namespace,
                incident.application_id,
                since_seconds=self._since_seconds,
                knowledge=self._knowledge,
                incidents=self._store,
                notes=self._notes,
                environment=incident.environment,
            )
        except ClusterNotConfiguredError:
            return self._keep(incident_id, trigger, self._failed(trigger, "No kubeconfig is configured for the cluster of this application", "cluster_not_configured"))
        except ValueError:
            return self._keep(incident_id, trigger, self._failed(trigger, "The incident has values that cannot be analysed", "invalid_parameters"))

        similar = [item for item in diagnosis.similar_incidents if item.incident.id != incident_id]
        diagnosis = diagnosis.model_copy(update={"similar_incidents": similar})
        cause = diagnosis.root_cause
        root_cause_text: str | None = None
        if diagnosis.status == "problem_found" and cause is not None:
            root_cause_text = f"{cause.title}. {cause.explanation}"[:MAX_ROOT_CAUSE_CHARS]

        result = NewAnalysis(
            trigger=trigger,
            status=diagnosis.status if diagnosis.status in ("problem_found", "no_problem_found", "no_data") else "failed",  # type: ignore[arg-type]
            root_cause_id=cause.id if cause is not None else None,
            confidence=cause.confidence if cause is not None else None,
            summary=diagnosis.summary[:4000],
            diagnosis=diagnosis.model_dump(mode="json"),
        )
        return self._keep(incident_id, trigger, result, root_cause_text, ",".join(diagnosis.evidence_sources))

    def analyze_automatically(self, incident_id: str) -> IncidentAnalysis | None:
        """The analysis that the worker starts. None if it was skipped (too soon, too many) or failed.

        Never raises.
        """
        try:
            existing = self._store.list_analyses(incident_id, limit=self._max_auto)
            if existing is None or len(existing) >= self._max_auto:
                return None
            if existing and (self._clock() - existing[0].created_at).total_seconds() < self._min_interval:
                return None
            return self.analyze(incident_id, "auto")
        except Exception as exc:  # noqa: BLE001 - an analysis problem must never stop event processing
            logger.warning("Automatic analysis failed (%s)", type(exc).__name__)
            return None

    # ---- internals ----

    @staticmethod
    def _failed(trigger: Trigger, summary: str, error: str) -> NewAnalysis:
        return NewAnalysis(trigger=trigger, status="failed", summary=summary, error=error)

    def _keep(
        self,
        incident_id: str,
        trigger: Trigger,
        result: NewAnalysis,
        root_cause: str | None = None,
        sources: str = "",
    ) -> IncidentAnalysis | None:
        saved = self._store.save_analysis(incident_id, result, root_cause)
        if saved is not None:
            audit_event(
                "incident_analyzed",
                incident_id=incident_id,
                trigger=trigger,
                status=saved.status,
                root_cause=saved.root_cause_id,
                confidence=saved.confidence,
                sources=sources,
            )
        return saved