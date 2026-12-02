"""Live test: the HTTP API answers using the real Ollama model."""

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.llm.health import check_ollama
from app.main import create_app

pytestmark = pytest.mark.integration


def test_chat_endpoint_with_real_ollama() -> None:
    settings = Settings(_env_file=None)
    status = check_ollama(settings)
    if not status.reachable or not status.model_available:
        pytest.skip(f"Ollama not ready: {status.error or status.available_models}")

    with TestClient(create_app(settings=settings)) as client:
        response = client.post("/api/v1/chat", json={"message": "Reply with one short sentence about Docker."})

    assert response.status_code == 200
    assert response.json()["reply"].strip() != ""
