"""Unit tests for the HTTP API using fake models (no Ollama needed)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.llm.health import OllamaStatus
from app.main import create_app
from app.tools.read_only import get_read_only_tools
from tests.fakes import RecordingFakeModel, ScriptedToolModel


def make_app(model: BaseChatModel) -> FastAPI:
    graph = build_agent_graph(model, checkpointer=MemorySaver(), tools=get_read_only_tools())
    return create_app(settings=Settings(_env_file=None), graph=graph)


def test_health_ok() -> None:
    with TestClient(make_app(RecordingFakeModel())) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_chat_returns_reply_and_thread_id() -> None:
    with TestClient(make_app(RecordingFakeModel(reply="hello"))) as client:
        response = client.post("/api/v1/chat", json={"message": "hi"})
    body = response.json()
    assert response.status_code == 200
    assert body["reply"] == "hello"
    assert body["thread_id"]
    assert body["tools_used"] == []


def test_chat_keeps_memory_per_thread() -> None:
    model = RecordingFakeModel(reply="ok")
    with TestClient(make_app(model)) as client:
        client.post("/api/v1/chat", json={"message": "first", "thread_id": "abc"})
        client.post("/api/v1/chat", json={"message": "second", "thread_id": "abc"})
        client.post("/api/v1/chat", json={"message": "other", "thread_id": "xyz"})
    # system + first + ok + second = 4 ; new thread = system + other = 2
    assert len(model.received[1]) == 4
    assert len(model.received[2]) == 2


def test_chat_rejects_blank_message() -> None:
    with TestClient(make_app(RecordingFakeModel())) as client:
        response = client.post("/api/v1/chat", json={"message": "   "})
    assert response.status_code == 422


def test_chat_rejects_invalid_thread_id() -> None:
    with TestClient(make_app(RecordingFakeModel())) as client:
        response = client.post("/api/v1/chat", json={"message": "hi", "thread_id": "bad id!"})
    assert response.status_code == 422


def test_chat_reports_tools_used() -> None:
    model = ScriptedToolModel(
        script=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_pod_status",
                        "args": {"application_id": "demo-api"},
                        "id": "c1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="It is crash looping."),
        ]
    )
    with TestClient(make_app(model)) as client:
        response = client.post("/api/v1/chat", json={"message": "status of demo-api?"})
    body = response.json()
    assert response.status_code == 200
    assert body["tools_used"] == ["get_pod_status"]
    assert body["reply"] == "It is crash looping."


def test_chat_model_failure_returns_502() -> None:
    with TestClient(make_app(RecordingFakeModel(fail=True))) as client:
        response = client.post("/api/v1/chat", json={"message": "hi"})
    assert response.status_code == 502
    assert "model exploded" not in response.text


def test_readiness_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.api.health.check_ollama",
        lambda settings: OllamaStatus(reachable=True, model_available=True, available_models=["llama3.2:3b"]),
    )
    with TestClient(make_app(RecordingFakeModel())) as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["ready"] is True


def test_readiness_returns_503_when_ollama_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.api.health.check_ollama",
        lambda settings: OllamaStatus(reachable=False, error="connection refused"),
    )
    with TestClient(make_app(RecordingFakeModel())) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["ready"] is False
