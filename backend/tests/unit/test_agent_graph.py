"""Unit tests for the agent graph using a fake model."""

import pytest
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.exceptions import AgentExecutionError
from tests.fakes import RecordingFakeModel


def thread(thread_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": thread_id}}


def test_graph_returns_model_reply() -> None:
    model = RecordingFakeModel(reply="hello from fake")
    graph = build_agent_graph(model, checkpointer=MemorySaver())
    result = graph.invoke({"messages": [HumanMessage(content="hi")]}, config=thread("t1"))
    assert result["messages"][-1].content == "hello from fake"


def test_system_prompt_is_sent_first() -> None:
    model = RecordingFakeModel()
    graph = build_agent_graph(model, checkpointer=MemorySaver())
    graph.invoke({"messages": [HumanMessage(content="hi")]}, config=thread("t1"))
    sent = model.received[0]
    assert isinstance(sent[0], SystemMessage)
    assert "OpsPilot AI" in str(sent[0].content)
    assert sent[1].content == "hi"


def test_history_is_kept_within_a_thread() -> None:
    model = RecordingFakeModel(reply="ok")
    graph = build_agent_graph(model, checkpointer=MemorySaver())
    graph.invoke({"messages": [HumanMessage(content="first")]}, config=thread("t1"))
    graph.invoke({"messages": [HumanMessage(content="second")]}, config=thread("t1"))
    # system + first + ok + second
    second_call = model.received[1]
    assert [str(m.content) for m in second_call[1:]] == ["first", "ok", "second"]


def test_threads_are_isolated() -> None:
    model = RecordingFakeModel()
    graph = build_agent_graph(model, checkpointer=MemorySaver())
    graph.invoke({"messages": [HumanMessage(content="in A")]}, config=thread("A"))
    graph.invoke({"messages": [HumanMessage(content="in B")]}, config=thread("B"))
    # Thread B must only see: system + its own message
    assert len(model.received[1]) == 2


def test_model_failure_becomes_agent_error() -> None:
    model = RecordingFakeModel(fail=True)
    graph = build_agent_graph(model, checkpointer=MemorySaver())
    with pytest.raises(AgentExecutionError):
        graph.invoke({"messages": [HumanMessage(content="hi")]}, config=thread("t1"))