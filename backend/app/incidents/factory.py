"""Build the incident analyzer for the event worker (the API builds its own from the objects it already has)."""

from app.core.config import Settings
from app.incidents.rca import IncidentAnalyzer
from app.incidents.store import IncidentStore
from app.integrations.cluster_readers import ClusterReaders
from app.integrations.k8s_reader import KubernetesSdkReader
from app.integrations.loki_reader import LokiHttpReader
from app.integrations.prometheus_reader import PrometheusHttpReader
from app.memory.notes import SqlNoteStore
from app.rag.service import KnowledgeService
from app.registry.store import RegistryStore


def build_incident_analyzer(settings: Settings, store: IncidentStore, registry: RegistryStore) -> IncidentAnalyzer | None:
    """The analyzer, or None if RCA_ENABLED is false. Readers connect only when an analysis runs."""
    if not settings.rca_enabled:
        return None
    default_reader = KubernetesSdkReader(
        config_path=settings.kube_config_path or None,
        context=settings.kube_context or None,
        timeout_seconds=settings.kube_api_timeout_seconds,
    )
    readers = ClusterReaders(
        registry,
        default_reader,
        settings.kube_configs,
        lambda path: KubernetesSdkReader(
            config_path=path, context=None, timeout_seconds=settings.kube_api_timeout_seconds
        ),
    )
    return IncidentAnalyzer(
        store,
        registry,
        readers,
        PrometheusHttpReader(settings.prometheus_url, timeout_seconds=settings.prometheus_timeout_seconds),
        LokiHttpReader(settings.loki_url, timeout_seconds=settings.loki_timeout_seconds),
        knowledge=KnowledgeService(settings),
        notes=SqlNoteStore(settings.database_url.get_secret_value()),
        since_minutes=settings.rca_since_minutes,
        min_interval_seconds=settings.rca_min_interval_seconds,
    )