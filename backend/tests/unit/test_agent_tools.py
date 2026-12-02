"""Unit tests for the tool-calling loop of the agent graph."""

import logging

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph, count_tool_rounds
from app.tools.read_only import get_read_only_tools
from tests.fakes import ScriptedToolModel


def thread(thread_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": thread_id}}


def tool_call_message(name: str, args: dict[str, object], call_id: str = "call-1") -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}])


def test_tool_call_round_trip() -> None:
    model = ScriptedToolModel(
        script=[
            tool_call_message("get_pod_status", {"application_id": "demo-api"}),
            AIMessage(content="The pod is crash looping."),
        ]
    )
    graph = build_agent_graph(model, checkpointer=MemorySaver(), tools=get_read_only_tools())
    result = graph.invoke({"messages": [HumanMessage(content="status of demo-api?")]}, config=thread("t1"))

    assert result["messages"][-1].content == "The pod is crash looping."
    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    assert "CrashLoopBackOff" in str(tool_messages[0].content)


def test_unknown_tool_is_denied() -> None:
    model = ScriptedToolModel(
        script=[
            tool_call_message("delete_everything", {"target": "prod"}),
            AIMessage(content="I cannot do that."),
        ]
    )
    graph = build_agent_graph(model, checkpointer=MemorySaver(), tools=get_read_only_tools())
    result = graph.invoke({"messages": [HumanMessage(content="delete prod")]}, config=thread("t1"))

    tool_message = next(m for m in result["messages"] if isinstance(m, ToolMessage))
    assert tool_message.status == "error"
    assert "not allowed" in str(tool_message.content)


def test_invalid_arguments_return_error_message() -> None:
    model = ScriptedToolModel(
        script=[
            tool_call_message("get_pod_status", {"application_id": "BAD ID!!"}),
            AIMessage(content="That ID is invalid."),
        ]
    )
    graph = build_agent_graph(model, checkpointer=MemorySaver(), tools=get_read_only_tools())
    result = graph.invoke({"messages": [HumanMessage(content="status?")]}, config=thread("t1"))

    tool_message = next(m for m in result["messages"] if isinstance(m, ToolMessage))
    assert tool_message.status == "error"


def test_tool_calls_are_audited(caplog: pytest.LogCaptureFixture) -> None:
    model = ScriptedToolModel(
        script=[
            tool_call_message("get_current_time", {}),
            AIMessage(content="done"),
        ]
    )
    graph = build_agent_graph(model, checkpointer=MemorySaver(), tools=get_read_only_tools())
    with caplog.at_level(logging.INFO, logger="opspilot.audit"):
        graph.invoke({"messages": [HumanMessage(content="time?")]}, config=thread("t1"))

    assert "tool_call" in caplog.text
    assert "get_current_time" in caplog.text


def test_tools_unbound_after_round_limit() -> None:
    model = ScriptedToolModel(
        script=[
            tool_call_message("get_current_time", {}),
            AIMessage(content="final answer"),
        ]
    )
    graph = build_agent_graph(
        model,
        checkpointer=MemorySaver(),
        tools=get_read_only_tools(),
        max_tool_rounds=1,
    )
    graph.invoke({"messages": [HumanMessage(content="time?")]}, config=thread("t1"))

    # First call had tools bound; after 1 tool round the model is called WITHOUT tools.
    assert model.bound_flags == [True, False]


def test_count_tool_rounds_only_counts_current_turn() -> None:
    messages = [
        HumanMessage(content="old question"),
        tool_call_message("get_current_time", {}, "a"),
        ToolMessage(content="x", tool_call_id="a", name="get_current_time"),
        AIMessage(content="old answer"),
        HumanMessage(content="new question"),
        tool_call_message("get_current_time", {}, "b"),
        ToolMessage(content="y", tool_call_id="b", name="get_current_time"),
    ]
    assert count_tool_rounds(messages) == 1
