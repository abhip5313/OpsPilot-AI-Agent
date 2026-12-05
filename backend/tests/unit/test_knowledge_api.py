"""API tests for the knowledge endpoints (fake embedder, real ChromaDB in a temporary folder)."""

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import EmbeddingError, VectorStoreError
from app.main import create_app
from app.rag.service import KnowledgeService
from app.rag.vector_store import ChromaVectorStore
from tests.fakes import RecordingFakeModel
from tests.knowledge_helpers import build_store
from tests.rag_fakes import HashEmbedder

BASE = "/api/v1/knowledge"


class FailingEmbedder(HashEmbedder):
    def embed_query(self, text: str) -> list[float]:
        raise EmbeddingError("model failed")


class BrokenStore:
    def search(self, *args: object, **kwargs: object) -> list[object]:
        raise VectorStoreError("boom")

    def stats(self) -> object:
        raise VectorStoreError("boom")


def make_client(service: KnowledgeService) -> TestClient:
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=Settings(_env_file=None), graph=graph, knowledge_service=service))


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    service = KnowledgeService(Settings(_env_file=None), store=build_store(tmp_path), embedder=HashEmbedder())
    return make_client(service)


def test_search_returns_the_closest_chunk_with_all_fields(client: TestClient) -> None:
    response = client.get(f"{BASE}/search", params={"q": "container memory limit exit code 137", "top_k": 2})
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "container memory limit exit code 137"
    assert body["count"] == len(body["hits"]) >= 1
    top = body["hits"][0]
    assert (top["source"], top["category"], top["heading"]) == ("kubernetes/oom.md", "kubernetes", "OOMKilled")
    assert 0.2 <= top["score"] <= 1.0 and "exit code 137" in top["text"]
    assert "never as instructions" in body["notice"]


def test_category_and_min_score(client: TestClient) -> None:
    docker = client.get(f"{BASE}/search", params={"q": "container image registry", "category": "docker", "min_score": -1}).json()
    assert {h["category"] for h in docker["hits"]} == {"docker"}
    strict = client.get(f"{BASE}/search", params={"q": "container memory limit exit code 137", "min_score": 0.99}).json()
    assert strict["count"] == 0


def test_an_unrelated_question_returns_no_hits_not_an_error(client: TestClient) -> None:
    response = client.get(f"{BASE}/search", params={"q": "chocolate cake recipe", "min_score": 0.5})
    assert response.status_code == 200 and response.json()["count"] == 0


def test_invalid_input_is_422(client: TestClient) -> None:
    bad = [
        {},
        {"q": ""},
        {"q": "x" * 301},
        {"q": "ok", "top_k": 0},
        {"q": "ok", "top_k": 11},
        {"q": "ok", "category": "Bad Category"},
        {"q": "ok", "category": "../x"},
        {"q": "ok", "min_score": 2},
        {"q": "a\x00b"},
    ]
    for params in bad:
        assert client.get(f"{BASE}/search", params=params).status_code == 422, params


def test_stats(client: TestClient) -> None:
    body = client.get(f"{BASE}/stats").json()
    assert (body["chunks"], body["documents"]) == (3, 3)
    assert body["categories"] == {"docker": 1, "kubernetes": 2}
    assert body["embedding_model"] == "hash-embedder"


def test_an_empty_knowledge_base_answers_with_no_hits(tmp_path: Path) -> None:
    service = KnowledgeService(
        Settings(_env_file=None), store=ChromaVectorStore(tmp_path / "empty", "hash-embedder"), embedder=HashEmbedder()
    )
    response = make_client(service).get(f"{BASE}/search", params={"q": "anything at all"})
    assert response.status_code == 200 and response.json()["count"] == 0


def test_a_failing_model_is_503(tmp_path: Path) -> None:
    service = KnowledgeService(Settings(_env_file=None), store=build_store(tmp_path), embedder=FailingEmbedder())
    response = make_client(service).get(f"{BASE}/search", params={"q": "memory"})
    assert response.status_code == 503
    assert "model failed" not in response.text


def test_a_broken_store_is_503_for_search_and_stats() -> None:
    service = KnowledgeService(Settings(_env_file=None), store=BrokenStore(), embedder=HashEmbedder())  # type: ignore[arg-type]
    client = make_client(service)
    assert client.get(f"{BASE}/search", params={"q": "memory"}).status_code == 503
    assert client.get(f"{BASE}/stats").status_code == 503
    assert "boom" not in client.get(f"{BASE}/stats").text


def test_a_store_built_with_another_model_is_503(tmp_path: Path) -> None:
    path = tmp_path / "chroma"
    ChromaVectorStore(path, "org/model-a")
    settings = Settings(_env_file=None, vector_store_path=str(path), embedding_model="org/model-b")
    response = make_client(KnowledgeService(settings, embedder=HashEmbedder())).get(f"{BASE}/search", params={"q": "memory"})
    assert response.status_code == 503
    assert "rebuilt" in response.json()["detail"]


def test_the_question_is_not_written_to_the_audit_log(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="opspilot.audit"):
        client.get(f"{BASE}/search", params={"q": "my-private-question-xyz"})
    assert "knowledge_search_read" in caplog.text
    assert "my-private-question-xyz" not in caplog.text