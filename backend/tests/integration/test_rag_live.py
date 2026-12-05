"""Live test: real embedding model + real ChromaDB (temporary folder). The first run downloads the model."""

from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.exceptions import EmbeddingError
from app.rag.embeddings import SentenceTransformerEmbedder
from app.rag.ingest import ingest_folder
from app.rag.vector_store import ChromaVectorStore

pytestmark = pytest.mark.integration

DOCS = {
    "kubernetes/oom.md": "# OOMKilled\n\nThe container used more memory than its limit, so the kernel killed it with exit code 137. Raise the memory limit or fix the leak.\n",
    "kubernetes/crash.md": "# CrashLoopBackOff\n\nThe container starts, fails and exits again and again. Kubernetes waits longer before every restart. Read the logs of the previous container.\n",
    "docker/image.md": "# ImagePullBackOff\n\nThe image cannot be downloaded. The image name or tag is wrong, or the registry needs credentials.\n",
    "general/cake.md": "# Chocolate cake\n\nMix flour, sugar and cocoa. Bake for forty minutes and let the cake cool before serving.\n",
}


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
    root = tmp_path_factory.mktemp("live-knowledge")
    for name, text in DOCS.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    vector_store = ChromaVectorStore(tmp_path_factory.mktemp("live-chroma"), embedder.model_name)
    report = ingest_folder(Path(root), vector_store, embedder)
    assert report.added == 4
    return vector_store


@pytest.mark.parametrize(
    ("question", "expected_source"),
    [
        ("why was my container killed for using too much memory", "kubernetes/oom.md"),
        ("my pod keeps restarting over and over", "kubernetes/crash.md"),
        ("cannot download the image from the registry", "docker/image.md"),
    ],
)
def test_the_right_document_is_found(store: ChromaVectorStore, embedder: SentenceTransformerEmbedder, question: str, expected_source: str) -> None:
    hits = store.search(embedder.embed_query(question), top_k=2)
    assert hits[0].source == expected_source
    assert hits[0].score > 0.3


def test_unrelated_documents_score_lower(store: ChromaVectorStore, embedder: SentenceTransformerEmbedder) -> None:
    hits = store.search(embedder.embed_query("container killed memory limit"), top_k=4)
    scores = {hit.source: hit.score for hit in hits}
    assert scores["kubernetes/oom.md"] > scores["general/cake.md"] + 0.2