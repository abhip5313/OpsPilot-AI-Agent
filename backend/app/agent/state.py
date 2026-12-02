"""State definition shared by all nodes of the agent graph."""

from typing import Annotated

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict


class AgentState(TypedDict):
    """State that flows through the agent graph.

    `messages` uses the `add_messages` reducer, so a node that returns new
    messages appends them to the history instead of replacing it.
    """

    messages: Annotated[list[AnyMessage], add_messages]