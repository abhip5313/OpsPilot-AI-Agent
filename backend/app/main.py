"""FastAPI application entry point."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from app.agent.checkpoint import build_checkpointer
from langgraph.graph.state import CompiledStateGraph
from redis import Redis

from app.agent.graph import build_agent_graph
from app.api import (
    analysis,
    chat,
    cicd,
    containers,
    diagnosis,
    events,
    evidence,
    health,
    incidents,
    k8s,
    knowledge,
    logs,
    memory,
    metrics,
    webhooks,
)
from app.core.config import Settings, get_settings
from app.events.sink import EventSink, InMemoryEventSink, RedisEventSink
from app.incidents.store import IncidentStore, SqlIncidentStore
from app.memory.notes import NoteStore, SqlNoteStore
from app.integrations.docker_reader import DockerReader, DockerSdkReader
from app.integrations.k8s_reader import K8sReader, KubernetesSdkReader
from opentelemetry.sdk.trace.export import SpanExporter
from app.core.telemetry import setup_telemetry
from app.integrations.github_reader import GitHubHttpReader, GitHubReader
from app.integrations.loki_reader import LokiHttpReader, LokiReader
from app.integrations.prometheus_reader import PrometheusHttpReader, PrometheusReader
from app.llm.factory import create_chat_model
from app.rag.service import KnowledgeService
from app.tools.ops_tools import build_ops_tools
from app.tools.read_only import get_read_only_tools


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Build the agent once at startup unless one was supplied (tests)."""
    settings: Settings = app.state.settings
    logging.basicConfig(level=settings.log_level, format="%(name)s | %(message)s")

    if getattr(app.state, "graph", None) is None:
        model = create_chat_model(settings)
        app.state.graph = build_agent_graph(
            model,
            checkpointer=build_checkpointer(settings),
            tools=[
                *get_read_only_tools(),
                *build_ops_tools(
                    app.state.knowledge,
                    app.state.incident_store,
                    app.state.note_store,
                    app.state.k8s_reader,
                    app.state.prometheus_reader,
                    app.state.loki_reader,
                ),
            ],
        )
    yield
    telemetry = getattr(app.state, "telemetry", None)
    if telemetry is not None:
        telemetry.shutdown()


def _build_event_sink(settings: Settings) -> EventSink:
    """Choose the event sink from configuration."""
    if settings.event_backend == "redis":
        client = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
        )
        return RedisEventSink(client, dedup_ttl_seconds=settings.event_dedup_ttl_seconds)
    return InMemoryEventSink()


def _build_k8s_reader(settings: Settings) -> K8sReader:
    """Create the Kubernetes reader. The kubeconfig is only loaded on first use."""
    return KubernetesSdkReader(
        config_path=settings.kube_config_path or None,
        context=settings.kube_context or None,
        timeout_seconds=settings.kube_api_timeout_seconds,
    )


def _build_prometheus_reader(settings: Settings) -> PrometheusReader:
    """Create the Prometheus reader. It only connects when a request is made."""
    return PrometheusHttpReader(
        settings.prometheus_url,
        timeout_seconds=settings.prometheus_timeout_seconds,
    )


def _build_loki_reader(settings: Settings) -> LokiReader:
    """Create the Loki reader. It only connects when a request is made."""
    return LokiHttpReader(settings.loki_url, timeout_seconds=settings.loki_timeout_seconds)


def _build_github_reader(settings: Settings) -> GitHubReader:
    """Create the GitHub reader. It only connects when a request is made."""
    token = settings.github_token.get_secret_value().strip() if settings.github_token else ""
    return GitHubHttpReader(
        settings.github_api_url, token=token or None, timeout_seconds=settings.github_timeout_seconds
    )


def create_app(
    settings: Settings | None = None,
    graph: CompiledStateGraph | None = None,
    event_sink: EventSink | None = None,
    docker_reader: DockerReader | None = None,
    k8s_reader: K8sReader | None = None,
    prometheus_reader: PrometheusReader | None = None,
    loki_reader: LokiReader | None = None,
    github_reader: GitHubReader | None = None,
    span_exporter: SpanExporter | None = None,
    knowledge_service: KnowledgeService | None = None,
    incident_store: IncidentStore | None = None,
    note_store: NoteStore | None = None,
) -> FastAPI:
    """Create the FastAPI application.

    Args:
        settings: Configuration. Defaults to the cached application settings.
        graph: A ready-made agent graph (used by tests). If omitted, the real
            graph is built at startup from the configured LLM provider.
        event_sink: Where accepted events are stored. Defaults to the sink
            selected by EVENT_BACKEND (memory or redis).
        docker_reader: Read-only Docker access. Defaults to the real Docker
            SDK reader, which connects lazily (Docker may be stopped).
        k8s_reader: Read-only Kubernetes access. Defaults to the real client,
            which loads the kubeconfig lazily (the cluster may be stopped).
        prometheus_reader: Read-only Prometheus access. Defaults to the real
            HTTP client, which connects lazily (the port-forward may be closed).
        span_exporter: Where trace spans go when OTEL_ENABLED=true (tests pass an in-memory one).
            Defaults to OTLP/HTTP on OTEL_EXPORTER_OTLP_ENDPOINT.
        github_reader: Read-only GitHub Actions access. Defaults to the real HTTP client
            (public repositories work without a token).
        loki_reader: Read-only Loki access. Defaults to the real HTTP client,
            which connects lazily (the port-forward may be closed).
    """
    resolved = settings or get_settings()
    application = FastAPI(
        title=resolved.app_name,
        version="0.7.0",
        description="Autonomous multi-application Cloud and DevOps intelligence agent.",
        lifespan=lifespan,
    )
    application.state.settings = resolved
    application.state.graph = graph
    application.state.event_sink = event_sink if event_sink is not None else _build_event_sink(resolved)
    application.state.docker_reader = docker_reader if docker_reader is not None else DockerSdkReader()
    application.state.knowledge = knowledge_service if knowledge_service is not None else KnowledgeService(resolved)
    application.state.note_store = (
        note_store if note_store is not None else SqlNoteStore(resolved.database_url.get_secret_value())
    )
    application.state.incident_store = (
        incident_store if incident_store is not None else SqlIncidentStore(resolved.database_url.get_secret_value())
    )
    application.state.k8s_reader = k8s_reader if k8s_reader is not None else _build_k8s_reader(resolved)
    application.state.loki_reader = loki_reader if loki_reader is not None else _build_loki_reader(resolved)
    application.state.github_reader = github_reader if github_reader is not None else _build_github_reader(resolved)
    application.state.prometheus_reader = (
        prometheus_reader if prometheus_reader is not None else _build_prometheus_reader(resolved)
    )
    application.include_router(health.router)
    application.include_router(chat.router)
    application.include_router(webhooks.router)
    application.include_router(events.router)
    application.include_router(containers.router)
    application.include_router(k8s.router)
    application.include_router(metrics.router)
    application.include_router(logs.router)
    application.include_router(evidence.router)
    application.include_router(cicd.router)
    application.include_router(knowledge.router)
    application.include_router(analysis.router)
    application.include_router(incidents.router)
    application.include_router(diagnosis.router)
    application.include_router(memory.router)
    application.state.telemetry = setup_telemetry(application, resolved, span_exporter)
    return application


app = create_app()