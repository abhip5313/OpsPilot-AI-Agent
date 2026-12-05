"""Live tests with the real model. The first run downloads it (about 90 MB, needs internet)."""

import math

import pytest

from app.core.config import Settings
from app.core.exceptions import EmbeddingError
from app.rag.embeddings import SentenceTransformerEmbedder, cosine_similarity

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def embedder() -> SentenceTransformerEmbedder:
    settings = Settings(_env_file=None)
    real = SentenceTransformerEmbedder(settings.embedding_model, settings.embedding_device, settings.embedding_batch_size)
    try:
        real.embed_query("warm up")
    except EmbeddingError:
        pytest.skip("Embedding model cannot be loaded (internet is needed for the first download)")
    return real


def test_dimension_and_normalization(embedder: SentenceTransformerEmbedder) -> None:
    assert embedder.dimension == 384
    vector = embedder.embed_query("pod keeps restarting")
    assert len(vector) == 384
    assert math.sqrt(sum(value * value for value in vector)) == pytest.approx(1.0, abs=1e-3)


def test_related_texts_are_closer_than_unrelated_ones(embedder: SentenceTransformerEmbedder) -> None:
    question, related, unrelated = embedder.embed_documents(
        ["why does my pod keep restarting", "CrashLoopBackOff: the container starts and exits again and again", "chocolate cake recipe"]
    )
    assert cosine_similarity(question, related) > cosine_similarity(question, unrelated) + 0.2


def test_batch_and_single_agree(embedder: SentenceTransformerEmbedder) -> None:
    batch = embedder.embed_documents(["OOMKilled", "ImagePullBackOff"])
    single = embedder.embed_query("OOMKilled")
    assert cosine_similarity(batch[0], single) == pytest.approx(1.0, abs=1e-3)