"""FastAPI application entry point."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph.state import CompiledStateGraph

from app.agent.graph import build_agent_graph
from app.api import chat, events, health, webhooks
from app.core.config import Settings, get_settings
from app.events.sink import EventSink, InMemoryEventSink
from app.llm.factory import create_chat_model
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
            checkpointer=MemorySaver(),
            tools=get_read_only_tools(),
        )
    yield


def create_app(
    settings: Settings | None = None,
    graph: CompiledStateGraph | None = None,
    event_sink: EventSink | None = None,
) -> FastAPI:
    """Create the FastAPI application.

    Args:
        settings: Configuration. Defaults to the cached application settings.
        graph: A ready-made agent graph (used by tests). If omitted, the real
            graph is built at startup from the configured LLM provider.
        event_sink: Where accepted events are stored. Defaults to in-memory.
    """
    resolved = settings or get_settings()
    application = FastAPI(
        title=resolved.app_name,
        version="0.2.0",
        description="Autonomous multi-application Cloud and DevOps intelligence agent.",
        lifespan=lifespan,
    )
    application.state.settings = resolved
    application.state.graph = graph
    application.state.event_sink = event_sink if event_sink is not None else InMemoryEventSink()
    application.include_router(health.router)
    application.include_router(chat.router)
    application.include_router(webhooks.router)
    application.include_router(events.router)
    return application


app = create_app()
