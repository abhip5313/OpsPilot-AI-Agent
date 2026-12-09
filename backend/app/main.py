"""FastAPI application entry point."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.agent.checkpoint import build_checkpointer
from langgraph.graph.state import CompiledStateGraph
from redis import Redis

from app.agent.graph import build_agent_graph
from app.api import (
    alerts,
    approvals,
    audit,
    executions,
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
    security,
    webhooks,
)
from app.core.config import Settings, get_settings
from app.events.sink import EventSink, InMemoryEventSink, RedisEventSink
from app.alerts.store import AlertStore, SqlAlertStore
from app.approvals.service import ApprovalService
from app.approvals.store import ApprovalStore, SqlApprovalStore
from app.audit.handler import install_audit_handler, remove_audit_handler
from app.auth.deps import authorize
from app.auth.service import AuthService
from app.auth.store import SqlUserStore, UserStore
from app.api import auth as auth_api
from app.api import users as users_api
from app.api import dashboard as dashboard_api
from app.dashboard.service import DashboardService
from app.security.service import SecurityReportService
from app.dashboard.stream import StreamLimiter
from app.audit.store import AuditStore, SqlAuditStore
from app.remediation.cluster_writers import ClusterWriters
from app.remediation.executor import RemediationExecutor
from app.remediation.k8s_writer import KubernetesSdkWriter
from app.remediation.store import ExecutionStore, SqlExecutionStore
from app.api import reports as reports_api
from app.api import verifications as verifications_api
from app.reports.builder import IncidentReportBuilder
from app.verification.service import RolloutVerifier
from app.verification.store import SqlVerificationStore, VerificationStore
from app.incidents.store import IncidentStore, SqlIncidentStore
from app.memory.notes import NoteStore, SqlNoteStore
from app.registry.store import RegistryStore, SqlRegistryStore
from app.api.registry import applications_router, clusters_router
from app.integrations.cluster_readers import ClusterReaders
from app.incidents.rca import IncidentAnalyzer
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

    audit_handler = install_audit_handler(app.state.audit_store) if settings.audit_db_enabled else None

    if settings.auth_enabled and app.state.auth_service is not None:
        username = settings.auth_bootstrap_admin_username
        password = settings.auth_bootstrap_admin_password
        if username and password:
            try:
                if app.state.auth_service.bootstrap_admin(username, password.get_secret_value()):
                    logging.getLogger("opspilot.auth").warning(
                        "The first administrator %s was created. Remove AUTH_BOOTSTRAP_ADMIN_* from .env now.", username
                    )
            except Exception as exc:  # noqa: BLE001 - a weak bootstrap password must stop nothing else; say why
                logging.getLogger("opspilot.auth").error("The first administrator was not created (%s)", type(exc).__name__)
        elif app.state.user_store.count() == 0:
            logging.getLogger("opspilot.auth").error(
                "Login is on but there is no user. Set AUTH_BOOTSTRAP_ADMIN_USERNAME and AUTH_BOOTSTRAP_ADMIN_PASSWORD."
            )
    elif not settings.auth_enabled:
        logging.getLogger("opspilot.auth").warning("AUTH_ENABLED=false: the API is open. Use this only on your own computer.")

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
    if audit_handler is not None:
        remove_audit_handler(audit_handler)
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
    registry_store: RegistryStore | None = None,
    cluster_readers: ClusterReaders | None = None,
    incident_analyzer: IncidentAnalyzer | None = None,
    alert_store: AlertStore | None = None,
    approval_store: ApprovalStore | None = None,
    audit_store: AuditStore | None = None,
    execution_store: ExecutionStore | None = None,
    executor: RemediationExecutor | None = None,
    verification_store: VerificationStore | None = None,
    verifier: RolloutVerifier | None = None,
    report_builder: IncidentReportBuilder | None = None,
    user_store: UserStore | None = None,
    security_service: SecurityReportService | None = None,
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
        version="0.8.0",
        description="Autonomous multi-application Cloud and DevOps intelligence agent.",
        lifespan=lifespan,
    )
    application.state.settings = resolved
    application.state.graph = graph
    application.state.event_sink = event_sink if event_sink is not None else _build_event_sink(resolved)
    application.state.docker_reader = docker_reader if docker_reader is not None else DockerSdkReader()
    application.state.knowledge = knowledge_service if knowledge_service is not None else KnowledgeService(resolved)
    application.state.registry_store = (
        registry_store
        if registry_store is not None
        else SqlRegistryStore(resolved.database_url.get_secret_value(), seed_demo=True)
    )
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
    application.state.cluster_readers = (
        cluster_readers
        if cluster_readers is not None
        else ClusterReaders(
            application.state.registry_store,
            application.state.k8s_reader,
            resolved.kube_configs,
            lambda path: KubernetesSdkReader(
                config_path=path, context=None, timeout_seconds=resolved.kube_api_timeout_seconds
            ),
        )
    )
    application.state.incident_analyzer = (
        incident_analyzer
        if incident_analyzer is not None
        else IncidentAnalyzer(
            application.state.incident_store,
            application.state.registry_store,
            application.state.cluster_readers,
            application.state.prometheus_reader,
            application.state.loki_reader,
            knowledge=application.state.knowledge,
            notes=application.state.note_store,
            since_minutes=resolved.rca_since_minutes,
            min_interval_seconds=resolved.rca_min_interval_seconds,
        )
    )
    application.state.alert_store = (
        alert_store if alert_store is not None else SqlAlertStore(resolved.database_url.get_secret_value())
    )
    application.state.audit_store = (
        audit_store if audit_store is not None else SqlAuditStore(resolved.database_url.get_secret_value())
    )
    application.state.approval_store = (
        approval_store
        if approval_store is not None
        else SqlApprovalStore(
            resolved.database_url.get_secret_value(),
            ttl_seconds=resolved.approval_ttl_minutes * 60,
            valid_seconds=resolved.approval_valid_minutes * 60,
        )
    )
    application.state.approval_service = ApprovalService(
        application.state.approval_store,
        application.state.incident_store,
        application.state.registry_store,
    )
    application.state.execution_store = (
        execution_store if execution_store is not None else SqlExecutionStore(resolved.database_url.get_secret_value())
    )
    application.state.executor = (
        executor
        if executor is not None
        else RemediationExecutor(
            application.state.approval_store,
            application.state.registry_store,
            ClusterWriters(
                resolved.executor_kubeconfigs,
                lambda path: KubernetesSdkWriter(path, timeout_seconds=resolved.kube_api_timeout_seconds),
            ),
            application.state.execution_store,
            enabled=resolved.executor_enabled,
            allowed_namespaces=resolved.executor_allowed_namespaces,
            cooldown_seconds=resolved.executor_cooldown_seconds,
        )
    )
    application.state.verification_store = (
        verification_store
        if verification_store is not None
        else SqlVerificationStore(resolved.database_url.get_secret_value())
    )
    application.state.verifier = (
        verifier
        if verifier is not None
        else RolloutVerifier(
            application.state.execution_store,
            application.state.verification_store,
            application.state.cluster_readers,
            application.state.incident_store,
            max_wait_seconds=resolved.verify_max_wait_seconds,
            poll_seconds=resolved.verify_poll_seconds,
            auto_resolve=resolved.verify_auto_resolve,
        )
    )
    application.state.report_builder = (
        report_builder
        if report_builder is not None
        else IncidentReportBuilder(
            application.state.incident_store,
            application.state.approval_store,
            application.state.execution_store,
            application.state.verification_store,
            application.state.audit_store,
        )
    )
    application.state.user_store = (
        user_store if user_store is not None else SqlUserStore(resolved.database_url.get_secret_value())
    )
    application.state.auth_service = (
        AuthService(
            application.state.user_store,
            resolved.auth_jwt_secret.get_secret_value(),  # type: ignore[union-attr]  # checked by the settings
            token_minutes=resolved.auth_token_minutes,
            max_failures=resolved.auth_max_failures,
            lockout_seconds=resolved.auth_lockout_seconds,
        )
        if resolved.auth_enabled
        else None
    )
    application.state.dashboard_service = DashboardService(
        application.state.incident_store,
        application.state.alert_store,
        application.state.approval_store,
        application.state.registry_store,
        cache_seconds=resolved.dashboard_cache_seconds,
    )
    application.state.security_service = (
        security_service
        if security_service is not None
        else SecurityReportService(
            resolved.security_reports_dir,
            max_report_bytes=resolved.security_max_report_mb * 1024 * 1024,
            max_reports=resolved.security_max_reports,
            max_findings_per_report=resolved.security_max_findings_per_report,
            cache_seconds=resolved.security_cache_seconds,
        )
    )
    application.state.stream_limiter = StreamLimiter(
        resolved.dashboard_stream_max_clients, lease_seconds=resolved.dashboard_stream_max_seconds + 60
    )
    # Every router goes through authorize(): it needs the role named in app/auth/policy.py (nothing if login is off).
    guarded = [Depends(authorize)]
    for router in (
        health.router,
        auth_api.router,
        users_api.router,
        dashboard_api.router,
        security.router,
        chat.router,
        webhooks.router,
        events.router,
        containers.router,
        k8s.router,
        metrics.router,
        logs.router,
        evidence.router,
        cicd.router,
        knowledge.router,
        analysis.router,
        incidents.router,
        alerts.router,
        approvals.router,
        audit.router,
        executions.router,
        verifications_api.router,
        reports_api.router,
        diagnosis.router,
        memory.router,
        clusters_router,
        applications_router,
    ):
        application.include_router(router, dependencies=guarded)
    if resolved.cors_allowed_origins:
        # The React dashboard runs on another origin (a Vite server), so the browser asks first (CORS).
        # The login is a Bearer token in a header, never a cookie, so credentials stay off.
        application.add_middleware(
            CORSMiddleware,
            allow_origins=resolved.cors_allowed_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
            expose_headers=["Retry-After", "WWW-Authenticate"],
            max_age=600,
        )
    application.state.telemetry = setup_telemetry(application, resolved, span_exporter)
    return application


app = create_app()