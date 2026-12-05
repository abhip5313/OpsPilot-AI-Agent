"""Run a diagnosis end to end: collect the evidence, analyse the logs, rank the causes."""

from app.analysis.diagnosis import Diagnosis, diagnose
from app.analysis.log_analyzer import analyze_entries, analyze_lines, lines_from_text
from app.evidence.collector import collect_evidence
from app.incidents.store import IncidentStore
from app.integrations.k8s_reader import K8sReader
from app.integrations.loki_reader import LokiReader
from app.integrations.prometheus_reader import PrometheusReader
from app.memory.notes import NoteStore
from app.rag.service import KnowledgeService


def diagnose_application(
    k8s: K8sReader,
    prometheus: PrometheusReader,
    loki: LokiReader,
    namespace: str,
    application: str,
    since_seconds: int = 1800,
    knowledge: KnowledgeService | None = None,
    incidents: IncidentStore | None = None,
    notes: NoteStore | None = None,
    environment: str | None = None,
) -> Diagnosis:
    """Diagnose one application from the live evidence (read-only).

    Raises:
        ValueError: invalid namespace, application or time range.
    """
    bundle = collect_evidence(k8s, prometheus, loki, namespace, application, since_seconds=since_seconds)
    analysis = analyze_entries(bundle.logs.entries) if bundle.logs is not None else None
    return diagnose(
        bundle, analysis, knowledge=knowledge, incidents=incidents, notes=notes, environment=environment, application=application
    )


def diagnose_text(
    text: str,
    knowledge: KnowledgeService | None = None,
    incidents: IncidentStore | None = None,
) -> Diagnosis:
    """Diagnose pasted log lines (no cluster needed)."""
    return diagnose(None, analyze_lines(lines_from_text(text)), knowledge=knowledge, incidents=incidents)