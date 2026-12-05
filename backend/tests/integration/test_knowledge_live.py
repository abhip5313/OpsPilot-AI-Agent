"""Live test: the real embedding model must find the right guide of the project knowledge base."""

from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.exceptions import EmbeddingError
from app.rag.embeddings import SentenceTransformerEmbedder
from app.rag.ingest import ingest_folder
from app.rag.vector_store import ChromaVectorStore

pytestmark = pytest.mark.integration

KNOWLEDGE = Path(__file__).resolve().parents[3] / "knowledge"

QUESTIONS = [
    ("why is my pod restarting again and again with back-off", "kubernetes/crashloopbackoff.md"),
    ("container killed with exit code 137 because of the memory limit", "kubernetes/oomkilled.md"),
    ("pod stuck in ErrImagePull cannot pull the image", "kubernetes/imagepullbackoff.md"),
    ("pod stays Pending and FailedScheduling says insufficient cpu", "kubernetes/pending-pods.md"),
    ("readiness probe failed and liveness probe restarts the container", "kubernetes/probes.md"),
    ("pod was evicted because the node has disk pressure", "kubernetes/evictions.md"),
    ("docker container shows unhealthy status", "docker/unhealthy-container.md"),
    ("what does docker exit code 139 or 127 mean", "docker/exit-codes.md"),
    ("docker container keeps restarting restart policy", "docker/container-restarts.md"),
    ("github actions workflow failed in a step", "cicd/github-actions-failures.md"),
    ("error acquiring the state lock", "terraform/state-lock.md"),
    ("terraform plan fails with undeclared reference or provider error", "terraform/plan-errors.md"),
    ("my application returns HTTP 500 internal server error", "http/http-500.md"),
]


@pytest.fixture(scope="module")
def embedder() -> SentenceTransformerEmbedder:
    settings = Settings(_env_file=None)
    real = SentenceTransformerEmbedder(settings.embedding_model, settings.embedding_device, settings.embedding_batch_size)
    try:
        real.embed_query("warm up")
    except EmbeddingError:
        pytest.skip("Embedding model cannot be loaded (internet is needed for the first download)")
    return real


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory, embedder: SentenceTransformerEmbedder) -> ChromaVectorStore:
    vector_store = ChromaVectorStore(tmp_path_factory.mktemp("knowledge-chroma"), embedder.model_name)
    report = ingest_folder(KNOWLEDGE, vector_store, embedder)
    assert report.added >= 13 and report.skipped == []
    return vector_store


@pytest.mark.parametrize(("question", "expected_source"), QUESTIONS)
def test_the_right_guide_is_in_the_top_three(
    store: ChromaVectorStore, embedder: SentenceTransformerEmbedder, question: str, expected_source: str
) -> None:
    sources = [hit.source for hit in store.search(embedder.embed_query(question), top_k=3)]
    assert expected_source in sources, f"{expected_source} not found for {question!r}: {sources}"