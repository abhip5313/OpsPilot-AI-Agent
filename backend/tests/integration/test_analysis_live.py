"""Live test: log analysis linked to the real guides (real embedding model, project knowledge/ folder)."""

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

CASES = [
    ("java.lang.OutOfMemoryError: Java heap space", "oom_killed", "kubernetes/oomkilled.md"),
    ("Error: Error acquiring the state lock", "terraform_lock", "terraform/state-lock.md"),
    ("##[error]Process completed with exit code 1.", "ci_step_failed", "cicd/github-actions-failures.md"),
    ("Failed to pull image acme/app:9.9: manifest unknown", "image_pull", "kubernetes/imagepullbackoff.md"),
    ("Readiness probe failed: connection refused", "probe_failed", "kubernetes/probes.md"),
    ('10.1.2.3 - - "GET /api/pets HTTP/1.1" 500 123', "http_5xx", "http/http-500.md"),
]


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    settings = Settings(_env_file=None)
    embedder = SentenceTransformerEmbedder(settings.embedding_model, settings.embedding_device, settings.embedding_batch_size)
    try:
        embedder.embed_query("warm up")
    except EmbeddingError:
        pytest.skip("Embedding model cannot be loaded (internet is needed for the first download)")
    store = ChromaVectorStore(tmp_path_factory.mktemp("analysis-chroma"), embedder.model_name)
    ingest_folder(KNOWLEDGE, store, embedder)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    service = KnowledgeService(settings, store=store, embedder=embedder)
    return TestClient(create_app(settings=settings, graph=graph, knowledge_service=service))


@pytest.mark.parametrize(("line", "rule_id", "expected_guide"), CASES)
def test_a_problem_is_linked_to_its_guide(client: TestClient, line: str, rule_id: str, expected_guide: str) -> None:
    body = client.post("/api/v1/analysis/logs", json={"text": line}).json()
    match = next(item for item in body["signatures"] if item["id"] == rule_id)
    sources = [guide["source"] for guide in match["guides"]]
    assert expected_guide in sources, f"{rule_id}: {sources}"


def test_a_mixed_log_lists_the_worst_problem_first(client: TestClient) -> None:
    text = "INFO started\nWARN slow query\nERROR dial tcp: lookup db: no such host\nOutOfMemoryError: Java heap space\n"
    body = client.post("/api/v1/analysis/logs", json={"text": text}).json()
    assert body["signatures"][0]["id"] == "oom_killed"
    assert body["error_lines"] == 2 and body["warning_lines"] == 1