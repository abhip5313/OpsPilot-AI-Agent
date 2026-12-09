"""Builds the dashboard summaries from the existing stores. It only READS and keeps nothing of its own.

The overview is cached for a short time (DASHBOARD_CACHE_SECONDS), so many open dashboards and live streams
cost the database about one summary every few seconds and not one per viewer.
"""

import hashlib
import json
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timezone

from app.alerts.store import AlertStore
from app.approvals.store import ApprovalStore
from app.dashboard.models import (
    AlertSummary,
    ApplicationHealth,
    ApplicationHealthPage,
    ApplicationState,
    ApprovalSummary,
    HealthState,
    IncidentSummary,
    Overview,
    RegistrySummary,
    SeverityCounts,
)
from app.incidents.models import Incident, IncidentStatus
from app.incidents.store import IncidentStore
from app.registry.models import Application
from app.registry.store import RegistryStore

SEVERITIES = ("critical", "high", "medium", "low")
SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}
RECENT_INCIDENTS = 5
PAGE = 100
MAX_ACTIVE_INCIDENTS_SCANNED = 500  # safety limit of the application list
MAX_APPLICATIONS = 500
MAX_CONSISTENCY_RETRIES = 3


def _health(active_by_severity: SeverityCounts) -> HealthState:
    if active_by_severity.critical > 0:
        return "critical"
    if active_by_severity.total > 0:
        return "degraded"
    return "healthy"


def _state(active: bool, highest: str | None) -> ApplicationState:
    if not active:
        return "inactive"
    if highest is None:
        return "healthy"
    return "critical" if highest == "critical" else "degraded"


class DashboardService:
    """Summaries for the web dashboard. Store errors are not caught here: the API turns them into HTTP 503."""

    def __init__(
        self,
        incidents: IncidentStore,
        alerts: AlertStore,
        approvals: ApprovalStore,
        registry: RegistryStore,
        *,
        cache_seconds: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._incidents = incidents
        self._alerts = alerts
        self._approvals = approvals
        self._registry = registry
        self._cache_seconds = cache_seconds
        self._clock = clock
        self._now = now
        self._lock = threading.Lock()
        self._cached: Overview | None = None
        self._cached_at = 0.0

    # ---- the overview ----

    def overview(self) -> Overview:
        """The numbers of the overview page. The same answer is reused for DASHBOARD_CACHE_SECONDS."""
        with self._lock:
            if self._cached is not None and self._clock() - self._cached_at < self._cache_seconds:
                return self._cached
            built = self._build_consistent_overview()
            self._cached = built
            self._cached_at = self._clock()
            return built

    def _count_incidents(self, status: IncidentStatus, severity: str | None = None) -> int:
        return self._incidents.list_incidents(status=status, severity=severity, limit=1).total

    def _build_consistent_overview(self) -> Overview:
        """The numbers come from separate queries, so a change in between can make them disagree (open + investigating
        must equal the sum of the severities). Look again a few times; the last look is used even if it still disagrees."""
        built = self._build_overview()
        for _ in range(MAX_CONSISTENCY_RETRIES):
            incidents = built.incidents
            if incidents.active == incidents.active_by_severity.total:
                break
            built = self._build_overview()
        return built

    def _build_overview(self) -> Overview:
        open_count = self._count_incidents(IncidentStatus.OPEN)
        investigating = self._count_incidents(IncidentStatus.INVESTIGATING)
        resolved = self._count_incidents(IncidentStatus.RESOLVED)

        by_severity = SeverityCounts()
        for severity in SEVERITIES:
            count = self._count_incidents(IncidentStatus.OPEN, severity) + self._count_incidents(
                IncidentStatus.INVESTIGATING, severity
            )
            setattr(by_severity, severity, count)

        new_alerts = SeverityCounts()
        for severity in SEVERITIES:
            setattr(new_alerts, severity, self._alerts.list_alerts("new", severity, None, 1, 0).total)

        pending = self._approvals.list_approvals(status="pending", limit=1).total
        applications_total = self._registry.list_applications(limit=1).total
        applications_active = self._registry.list_applications(active_only=True, limit=1).total
        recent = self._incidents.list_incidents(limit=RECENT_INCIDENTS).items

        body = {
            "health": _health(by_severity),
            "incidents": IncidentSummary(
                open=open_count,
                investigating=investigating,
                resolved=resolved,
                active=open_count + investigating,
                active_by_severity=by_severity,
            ),
            "alerts": AlertSummary(new=new_alerts.total, new_by_severity=new_alerts),
            "approvals": ApprovalSummary(pending=pending),
            "registry": RegistrySummary(
                applications_total=applications_total,
                applications_active=applications_active,
                clusters=len(self._registry.list_clusters()),
            ),
            "recent_incidents": recent,
        }
        return Overview(generated_at=self._now(), version=_fingerprint(body), **body)  # type: ignore[arg-type]

    # ---- the applications ----

    def applications(self, environment: str | None = None) -> ApplicationHealthPage:
        """Every registered application with the state worked out from its active incidents."""
        applications: list[Application] = []
        truncated = False
        offset = 0
        while True:
            page = self._registry.list_applications(environment=environment, limit=PAGE, offset=offset)
            applications.extend(page.items)
            offset += PAGE
            if offset >= page.total or not page.items:
                break
            if len(applications) >= MAX_APPLICATIONS:
                truncated = True
                break
        applications = applications[:MAX_APPLICATIONS]

        active_by_app, scan_truncated = self._active_incidents_by_application()
        truncated = truncated or scan_truncated

        items: list[ApplicationHealth] = []
        for application in applications:
            incidents = active_by_app.get(application.id, [])
            highest = max((i.severity for i in incidents), key=lambda s: SEVERITY_RANK.get(s, -1), default=None)
            latest = max(incidents, key=lambda i: i.updated_at, default=None)
            items.append(
                ApplicationHealth(
                    id=application.id,
                    name=application.name,
                    environment=application.environment,
                    cluster_id=application.cluster_id,
                    namespace=application.namespace,
                    active=application.active,
                    state=_state(application.active, highest),
                    active_incidents=len(incidents),
                    highest_severity=highest,
                    latest_incident=latest,
                )
            )
        return ApplicationHealthPage(generated_at=self._now(), total=len(items), items=items, truncated=truncated)

    def _active_incidents_by_application(self) -> tuple[dict[str, list[Incident]], bool]:
        grouped: dict[str, list[Incident]] = defaultdict(list)
        scanned = 0
        truncated = False
        for status in (IncidentStatus.OPEN, IncidentStatus.INVESTIGATING):
            offset = 0
            while True:
                if scanned >= MAX_ACTIVE_INCIDENTS_SCANNED:
                    # the limit is reached: only say "truncated" if there really is more of this status
                    truncated = truncated or bool(self._incidents.list_incidents(status=status, limit=1, offset=offset).items)
                    break
                page = self._incidents.list_incidents(status=status, limit=PAGE, offset=offset)
                for incident in page.items:
                    grouped[incident.application_id].append(incident)
                scanned += len(page.items)
                offset += PAGE
                if offset >= page.total or not page.items:
                    break
        return grouped, truncated


def _plain(value: object) -> object:
    """Turn models (also inside lists) into plain JSON data."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")  # type: ignore[attr-defined]
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _fingerprint(body: dict[str, object]) -> str:
    """A short id of everything the overview shows (not of the time), so a client can tell if anything changed."""
    text = json.dumps({key: _plain(value) for key, value in body.items()}, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
