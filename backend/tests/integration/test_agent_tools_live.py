"""Live test: real Ollama decides to call a tool."""

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.llm.factory import create_chat_model
from app.llm.health import check_ollama
from app.tools.read_only import get_read_only_tools

pytestmark = pytest.mark.integration


def test_real_model_calls_a_tool_for_app_status() -> None:
    settings = Settings(_env_file=None)
    status = check_ollama(settings)
    if not status.reachable or not status.model_available:
        pytest.skip(f"Ollama not ready: {status.error or status.available_models}")

    graph = build_agent_graph(
        create_chat_model(settings),
        checkpointer=MemorySaver(),
        tools=get_read_only_tools(),
    )
    config: RunnableConfig = {"configurable": {"thread_id": "live-tools-1"}}
    result = graph.invoke(
        {"messages": [HumanMessage(content="What is the pod status of the application demo-api?")]},
        config=config,
    )

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert tool_messages, "the model never called a tool"
    assert str(result["messages"][-1].content).strip() != ""
