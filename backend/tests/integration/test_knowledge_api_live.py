"""Live test: the knowledge API with the real embedding model and the project knowledge/ folder."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import EmbeddingError
from app.main import create_app
from app.rag.embeddings import SentenceTransformerEmbedder
from app.rag.ingest import ingest_folder
from app.rag.service import KnowledgeService
from app.rag.vector_store import ChromaVectorStore
from tests.fakes import RecordingFakeModel

pytestmark = pytest.mark.integration

KNOWLEDGE = Path(__file__).resolve().parents[3] / "knowledge"


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    settings = Settings(_env_file=None)
    embedder = SentenceTransformerEmbedder(settings.embedding_model, settings.embedding_device, settings.embedding_batch_size)
    try:
        embedder.embed_query("warm up")
    except EmbeddingError:
        pytest.skip("Embedding model cannot be loaded (internet is needed for the first download)")
    store = ChromaVectorStore(tmp_path_factory.mktemp("knowledge-api-chroma"), embedder.model_name)
    ingest_folder(KNOWLEDGE, store, embedder)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    service = KnowledgeService(settings, store=store, embedder=embedder)
    return TestClient(create_app(settings=settings, graph=graph, knowledge_service=service))


@pytest.mark.parametrize(
    ("question", "expected_source"),
    [
        ("why was my pod killed with exit code 137", "kubernetes/oomkilled.md"),
        ("error acquiring the state lock", "terraform/state-lock.md"),
        ("my API returns 500 after deployment", "http/http-500.md"),
    ],
)
def test_the_api_finds_the_right_guide(client: TestClient, question: str, expected_source: str) -> None:
    response = client.get("/api/v1/knowledge/search", params={"q": question, "top_k": 3})
    assert response.status_code == 200
    body = response.json()
    assert body["hits"][0]["source"] == expected_source
    assert body["hits"][0]["score"] > 0.3


def test_category_filter_and_stats(client: TestClient) -> None:
    hits = client.get("/api/v1/knowledge/search", params={"q": "container keeps failing", "category": "docker", "top_k": 5}).json()["hits"]
    assert hits and {h["category"] for h in hits} == {"docker"}
    stats = client.get("/api/v1/knowledge/stats").json()
    assert stats["documents"] >= 13 and set(stats["categories"]) >= {"kubernetes", "docker", "cicd", "terraform", "http"}