"""LangGraph workflow for the OpsPilot AI agent."""

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agent.prompts import SYSTEM_PROMPT
from app.agent.state import AgentState
from app.core.exceptions import AgentExecutionError


def build_agent_graph(
    model: BaseChatModel,
    checkpointer: BaseCheckpointSaver | None = None,
) -> CompiledStateGraph:
    """Build and compile the agent graph.

    Args:
        model: The chat model used by the assistant node.
        checkpointer: Optional saver that stores state per thread_id,
            which gives the agent conversation memory.
    """

    def assistant_node(state: AgentState) -> dict[str, list[BaseMessage]]:
        """Call the LLM with the system prompt plus the conversation so far."""
        messages: list[BaseMessage] = [
            SystemMessage(content=SYSTEM_PROMPT),
            *state["messages"],
        ]
        try:
            response = model.invoke(messages)
        except Exception as exc:  # noqa: BLE001 - convert any provider failure
            raise AgentExecutionError(f"The language model call failed: {exc}") from exc
        return {"messages": [response]}

    builder = StateGraph(AgentState)
    builder.add_node("assistant", assistant_node)
    builder.add_edge(START, "assistant")
    builder.add_edge("assistant", END)
    return builder.compile(checkpointer=checkpointer)