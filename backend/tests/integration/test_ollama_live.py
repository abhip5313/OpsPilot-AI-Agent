"""Integration test that talks to the real local Ollama server."""

import pytest

from app.core.config import Settings
from app.llm.factory import create_chat_model
from app.llm.health import check_ollama

pytestmark = pytest.mark.integration


def test_real_ollama_answers_a_prompt() -> None:
    settings = Settings(_env_file=None)
    status = check_ollama(settings)
    if not status.reachable or not status.model_available:
        pytest.skip(f"Ollama not ready: {status.error or status.available_models}")

    model = create_chat_model(settings)
    reply = model.invoke("Reply with exactly one word: pong")
    assert "pong" in str(reply.content).lower()