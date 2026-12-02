"""FastAPI dependencies shared by the routers."""

from typing import Annotated

from fastapi import Depends, Request
from langgraph.graph.state import CompiledStateGraph

from app.core.config import Settings
from app.events.sink import EventSink


def get_graph(request: Request) -> CompiledStateGraph:
    """Return the agent graph created at application startup."""
    return request.app.state.graph


def get_app_settings(request: Request) -> Settings:
    """Return the settings the application was created with."""
    return request.app.state.settings


def get_event_sink(request: Request) -> EventSink:
    """Return the event sink created with the application."""
    return request.app.state.event_sink


GraphDep = Annotated[CompiledStateGraph, Depends(get_graph)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
EventSinkDep = Annotated[EventSink, Depends(get_event_sink)]
