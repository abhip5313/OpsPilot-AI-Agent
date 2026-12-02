"""Test doubles for language models."""

from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field


class RecordingFakeModel(BaseChatModel):
    """A fake chat model that returns a fixed reply and records its inputs."""

    reply: str = "fake reply"
    fail: bool = False
    received: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "recording-fake"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.received.append(list(messages))
        if self.fail:
            raise RuntimeError("model exploded")
        message = AIMessage(content=self.reply)
        return ChatResult(generations=[ChatGeneration(message=message)])