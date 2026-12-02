"""Request and response models for the chat endpoint."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ThreadId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class ChatRequest(BaseModel):
    """A user message sent to the agent."""

    model_config = ConfigDict(str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=4000, description="The user's message.")
    thread_id: ThreadId | None = Field(
        default=None,
        description="Conversation ID. Omit to start a new conversation; reuse it to continue one.",
    )


class ChatResponse(BaseModel):
    """The agent's reply."""

    thread_id: str
    reply: str
    tools_used: list[str] = Field(default_factory=list)
