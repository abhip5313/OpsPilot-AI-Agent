"""Unit tests for the LLM factory."""

import pytest
from langchain_ollama import ChatOllama

from app.core.config import Settings
from app.core.exceptions import LLMConfigurationError
from app.llm.factory import create_chat_model


def test_creates_ollama_model_from_settings() -> None:
    settings = Settings(_env_file=None, llm_provider="ollama", ollama_model="llama3.2:3b")
    model = create_chat_model(settings)
    assert isinstance(model, ChatOllama)
    assert model.model == "llama3.2:3b"


def test_gemini_is_not_implemented_yet() -> None:
    settings = Settings(_env_file=None, llm_provider="gemini", gemini_api_key="dummy-key")
    with pytest.raises(LLMConfigurationError):
        create_chat_model(settings)