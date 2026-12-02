"""Factory that builds the chat model for the configured LLM provider."""

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_ollama import ChatOllama

from app.core.config import Settings
from app.core.exceptions import LLMConfigurationError


def create_chat_model(settings: Settings) -> BaseChatModel:
    """Create a LangChain chat model for the provider chosen in settings.

    Temperature is 0 because an operations agent should be consistent,
    not creative.
    """
    if settings.llm_provider == "ollama":
        return ChatOllama(
            model=settings.ollama_model,
            base_url=settings.ollama_base_url,
            temperature=0,
            client_kwargs={"timeout": settings.ollama_timeout_seconds},
        )

    if settings.llm_provider == "gemini":
        raise LLMConfigurationError(
            "The Gemini provider is not implemented yet. Use LLM_PROVIDER=ollama for now."
        )

    raise LLMConfigurationError(f"Unknown LLM provider: {settings.llm_provider}")