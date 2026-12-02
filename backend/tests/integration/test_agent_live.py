"""Live test: the agent with real Ollama remembers earlier messages."""

import pytest
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.llm.factory import create_chat_model
from app.llm.health import check_ollama

pytestmark = pytest.mark.integration


def test_agent_remembers_codeword_across_turns() -> None:
    settings = Settings(_env_file=None)
    status = check_ollama(settings)
    if not status.reachable or not status.model_available:
        pytest.skip(f"Ollama not ready: {status.error or status.available_models}")

    graph = build_agent_graph(create_chat_model(settings), checkpointer=MemorySaver())
    config: RunnableConfig = {"configurable": {"thread_id": "live-1"}}

    graph.invoke(
        {"messages": [HumanMessage(content="Remember this codeword: BLUE-FALCON. Reply only OK.")]},
        config=config,
    )
    result = graph.invoke(
        {"messages": [HumanMessage(content="What was the codeword I gave you?")]},
        config=config,
    )
    assert "falcon" in str(result["messages"][-1].content).lower()