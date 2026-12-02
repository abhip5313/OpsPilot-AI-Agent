"""Test doubles for language models."""

from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field


class RecordingFakeModel(BaseChatModel):
    """A fake chat model that returns a fixed reply and records its inputs.

    It accepts tools (bind_tools) but never calls them.
    """

    reply: str = "fake reply"
    fail: bool = False
    received: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "recording-fake"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "RecordingFakeModel":  # type: ignore[override]
        return self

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


class ScriptedToolModel(BaseChatModel):
    """A fake model that replays a script of AI messages (may include tool calls).

    `bound_flags` records, for every call, whether tools were bound to the model.
    """

    script: list[AIMessage] = Field(default_factory=list)
    bound_flags: list[bool] = Field(default_factory=list)
    tools_bound: bool = False

    @property
    def _llm_type(self) -> str:
        return "scripted-tool-fake"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "ScriptedToolModel":  # type: ignore[override]
        # model_copy is shallow, so the script and bound_flags lists are shared.
        return self.model_copy(update={"tools_bound": True})

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.bound_flags.append(self.tools_bound)
        if not self.script:
            raise RuntimeError("scripted model ran out of replies")
        message = self.script.pop(0)
        return ChatResult(generations=[ChatGeneration(message=message)])
