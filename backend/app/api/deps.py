"""FastAPI dependencies shared by the routers."""

from typing import Annotated

from fastapi import Depends, Request
from langgraph.graph.state import CompiledStateGraph

from app.core.config import Settings
from app.events.sink import EventSink
from app.alerts.store import AlertStore
from app.approvals.service import ApprovalService
from app.approvals.store import ApprovalStore
from app.audit.store import AuditStore
from app.remediation.executor import RemediationExecutor
from app.remediation.store import ExecutionStore
from app.reports.builder import IncidentReportBuilder
from app.verification.service import RolloutVerifier
from app.verification.store import VerificationStore
from app.incidents.store import IncidentStore
from app.memory.notes import NoteStore
from app.registry.store import RegistryStore
from app.integrations.cluster_readers import ClusterReaders
from app.incidents.rca import IncidentAnalyzer
from app.integrations.docker_reader import DockerReader
from app.integrations.github_reader import GitHubReader
from app.integrations.k8s_reader import K8sReader
from app.integrations.loki_reader import LokiReader
from app.integrations.prometheus_reader import PrometheusReader
from app.rag.service import KnowledgeService


def get_graph(request: Request) -> CompiledStateGraph:
    """Return the agent graph created at application startup."""
    return request.app.state.graph


def get_app_settings(request: Request) -> Settings:
    """Return the settings the application was created with."""
    return request.app.state.settings


def get_event_sink(request: Request) -> EventSink:
    """Return the event sink created with the application."""
    return request.app.state.event_sink


def get_docker_reader(request: Request) -> DockerReader:
    """Return the Docker reader created with the application."""
    return request.app.state.docker_reader


def get_k8s_reader(request: Request) -> K8sReader:
    """Return the Kubernetes reader created with the application."""
    return request.app.state.k8s_reader


def get_prometheus_reader(request: Request) -> PrometheusReader:
    """Return the Prometheus reader created with the application."""
    return request.app.state.prometheus_reader


def get_loki_reader(request: Request) -> LokiReader:
    """Return the Loki reader created with the application."""
    return request.app.state.loki_reader


def get_github_reader(request: Request) -> GitHubReader:
    """Return the GitHub reader created with the application."""
    return request.app.state.github_reader


GraphDep = Annotated[CompiledStateGraph, Depends(get_graph)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
EventSinkDep = Annotated[EventSink, Depends(get_event_sink)]
DockerReaderDep = Annotated[DockerReader, Depends(get_docker_reader)]
K8sReaderDep = Annotated[K8sReader, Depends(get_k8s_reader)]
PrometheusReaderDep = Annotated[PrometheusReader, Depends(get_prometheus_reader)]
LokiReaderDep = Annotated[LokiReader, Depends(get_loki_reader)]
GitHubReaderDep = Annotated[GitHubReader, Depends(get_github_reader)]

def get_knowledge(request: Request) -> KnowledgeService:
    """Return the knowledge base service created with the application."""
    return request.app.state.knowledge


KnowledgeDep = Annotated[KnowledgeService, Depends(get_knowledge)]


def get_incident_store(request: Request) -> IncidentStore:
    """Return the incident store created with the application."""
    return request.app.state.incident_store


IncidentStoreDep = Annotated[IncidentStore, Depends(get_incident_store)]


def get_note_store(request: Request) -> NoteStore:
    """Return the notes store created with the application."""
    return request.app.state.note_store


NoteStoreDep = Annotated[NoteStore, Depends(get_note_store)]


def get_registry_store(request: Request) -> RegistryStore:
    """Return the application registry created with the application."""
    return request.app.state.registry_store


RegistryStoreDep = Annotated[RegistryStore, Depends(get_registry_store)]


def get_cluster_readers(request: Request) -> ClusterReaders:
    """Return the per-cluster readers created with the application."""
    return request.app.state.cluster_readers


ClusterReadersDep = Annotated[ClusterReaders, Depends(get_cluster_readers)]


def get_incident_analyzer(request: Request) -> IncidentAnalyzer:
    """Return the incident analyzer created with the application."""
    return request.app.state.incident_analyzer


IncidentAnalyzerDep = Annotated[IncidentAnalyzer, Depends(get_incident_analyzer)]


def get_alert_store(request: Request) -> AlertStore:
    """Return the alert store created with the application."""
    return request.app.state.alert_store


AlertStoreDep = Annotated[AlertStore, Depends(get_alert_store)]


def get_approval_service(request: Request) -> ApprovalService:
    """Return the approval service created with the application."""
    return request.app.state.approval_service


def get_approval_store(request: Request) -> ApprovalStore:
    """Return the approval store created with the application."""
    return request.app.state.approval_store


def get_audit_store(request: Request) -> AuditStore:
    """Return the audit store created with the application."""
    return request.app.state.audit_store


ApprovalServiceDep = Annotated[ApprovalService, Depends(get_approval_service)]
ApprovalStoreDep = Annotated[ApprovalStore, Depends(get_approval_store)]
AuditStoreDep = Annotated[AuditStore, Depends(get_audit_store)]


def get_executor(request: Request) -> RemediationExecutor:
    """Return the controlled executor created with the application."""
    return request.app.state.executor


def get_execution_store(request: Request) -> ExecutionStore:
    """Return the execution store created with the application."""
    return request.app.state.execution_store


ExecutorDep = Annotated[RemediationExecutor, Depends(get_executor)]
ExecutionStoreDep = Annotated[ExecutionStore, Depends(get_execution_store)]


def get_verifier(request: Request) -> RolloutVerifier:
    """Return the rollout verifier created with the application."""
    return request.app.state.verifier


def get_verification_store(request: Request) -> VerificationStore:
    """Return the verification store created with the application."""
    return request.app.state.verification_store


def get_report_builder(request: Request) -> IncidentReportBuilder:
    """Return the incident report builder created with the application."""
    return request.app.state.report_builder


VerifierDep = Annotated[RolloutVerifier, Depends(get_verifier)]
VerificationStoreDep = Annotated[VerificationStore, Depends(get_verification_store)]
ReportBuilderDep = Annotated[IncidentReportBuilder, Depends(get_report_builder)]
