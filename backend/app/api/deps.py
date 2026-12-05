"""FastAPI dependencies shared by the routers."""

from typing import Annotated

from fastapi import Depends, Request
from langgraph.graph.state import CompiledStateGraph

from app.core.config import Settings
from app.events.sink import EventSink
from app.incidents.store import IncidentStore
from app.memory.notes import NoteStore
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
