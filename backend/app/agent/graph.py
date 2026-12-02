"""LangGraph workflow for the OpsPilot AI agent."""

from collections.abc import Sequence
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agent.prompts import SYSTEM_PROMPT
from app.agent.state import AgentState
from app.core.audit import audit_event
from app.core.exceptions import AgentExecutionError

DEFAULT_MAX_TOOL_ROUNDS = 4


def count_tool_rounds(messages: Sequence[AnyMessage]) -> int:
    """Count how many times the model requested tools since the last user message."""
    rounds = 0
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, AIMessage) and message.tool_calls:
            rounds += 1
    return rounds


def _run_tool_call(call: ToolCall, registry: dict[str, BaseTool]) -> ToolMessage:
    """Execute one requested tool call, enforcing the allowlist and auditing it."""
    name = call["name"]
    args = call.get("args", {})
    call_id = call.get("id") or "missing-id"

    tool = registry.get(name)
    if tool is None:
        audit_event("tool_denied", tool=name, args=args, reason="not in allowlist")
        return ToolMessage(
            content=f"Error: tool '{name}' is not allowed. Allowed tools: {sorted(registry)}",
            tool_call_id=call_id,
            name=name,
            status="error",
        )

    try:
        output = tool.invoke(args)
    except Exception as exc:  # noqa: BLE001 - report any tool failure to the model
        audit_event("tool_error", tool=name, args=args, error=str(exc))
        return ToolMessage(
            content=f"Error: {exc}",
            tool_call_id=call_id,
            name=name,
            status="error",
        )

    audit_event("tool_call", tool=name, args=args, output_chars=len(str(output)))
    return ToolMessage(content=str(output), tool_call_id=call_id, name=name)


def build_agent_graph(
    model: BaseChatModel,
    checkpointer: BaseCheckpointSaver | None = None,
    tools: Sequence[BaseTool] = (),
    max_tool_rounds: int = DEFAULT_MAX_TOOL_ROUNDS,
) -> CompiledStateGraph:
    """Build and compile the agent graph.

    Args:
        model: The chat model used by the assistant node.
        checkpointer: Optional saver that stores state per thread_id.
        tools: The allowlist of tools the agent may call. Empty means no tools.
        max_tool_rounds: After this many tool rounds in one turn, the model is
            called without tools so it must give a final answer.
    """
    registry: dict[str, BaseTool] = {t.name: t for t in tools}
    model_with_tools: Runnable[Any, Any] | None = model.bind_tools(list(tools)) if tools else None

    def assistant_node(state: AgentState) -> dict[str, list[BaseMessage]]:
        """Call the LLM with the system prompt plus the conversation so far."""
        rounds = count_tool_rounds(state["messages"])
        active: Runnable[Any, Any] = model
        if model_with_tools is not None and rounds < max_tool_rounds:
            active = model_with_tools

        messages: list[BaseMessage] = [
            SystemMessage(content=SYSTEM_PROMPT),
            *state["messages"],
        ]
        try:
            response = active.invoke(messages)
        except Exception as exc:  # noqa: BLE001 - convert any provider failure
            raise AgentExecutionError(f"The language model call failed: {exc}") from exc
        return {"messages": [response]}

    def tools_node(state: AgentState) -> dict[str, list[BaseMessage]]:
        """Run every tool call requested by the last model message."""
        last = state["messages"][-1]
        if not isinstance(last, AIMessage):
            return {"messages": []}
        results: list[BaseMessage] = [_run_tool_call(call, registry) for call in last.tool_calls]
        return {"messages": results}

    def route_after_assistant(state: AgentState) -> str:
        """Go to the tools node if the model asked for tools, otherwise finish."""
        last = state["messages"][-1]
        if isinstance(last, AIMessage) and last.tool_calls:
            return "tools"
        return END

    builder = StateGraph(AgentState)
    builder.add_node("assistant", assistant_node)
    builder.add_node("tools", tools_node)
    builder.add_edge(START, "assistant")
    builder.add_conditional_edges("assistant", route_after_assistant, {"tools": "tools", END: END})
    builder.add_edge("tools", "assistant")
    return builder.compile(checkpointer=checkpointer)
