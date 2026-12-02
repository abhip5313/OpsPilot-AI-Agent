"""Run one chat turn through the agent graph."""

from dataclasses import dataclass

from langchain_core.messages import BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph


@dataclass(frozen=True)
class AgentReply:
    """The agent's answer to one user message."""

    reply: str
    tools_used: list[str]


def tools_used_this_turn(messages: list[BaseMessage]) -> list[str]:
    """Return names of tools that ran since the last user message, in order."""
    used: list[str] = []
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, ToolMessage) and message.name:
            used.append(message.name)
    return list(reversed(used))


def run_agent_turn(graph: CompiledStateGraph, message: str, thread_id: str) -> AgentReply:
    """Send one user message to the agent and return its reply.

    Raises AgentExecutionError if the language model call fails.
    """
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
    result = graph.invoke({"messages": [HumanMessage(content=message)]}, config=config)
    messages: list[BaseMessage] = result["messages"]
    return AgentReply(
        reply=str(messages[-1].content),
        tools_used=tools_used_this_turn(messages),
    )
