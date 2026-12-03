"""Data model of the evidence bundle (input for the later root-cause analysis)."""

from pydantic import BaseModel, Field

from app.integrations.k8s_models import PodInfo
from app.integrations.loki_models import EventSearchResult, LogSearchResult
from app.integrations.prometheus_models import MetricSnapshot


class EvidenceBundle(BaseModel):
    """Everything OpsPilot can read about one application in one namespace.

    A source that could not be read is None and is named in warnings, so a partial
    bundle is never mistaken for a complete one. findings are plain sentences built
    by fixed rules (no LLM), each starting with the source that produced it.
    """

    namespace: str
    application: str
    since_seconds: int
    collected_at: str  # ISO 8601, UTC
    available_sources: list[str] = Field(default_factory=list)  # kubernetes, metrics, events, logs
    pods: list[PodInfo] | None = None
    metrics: MetricSnapshot | None = None
    events: EventSearchResult | None = None
    logs: LogSearchResult | None = None
    findings: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)