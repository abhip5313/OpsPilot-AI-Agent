"""Unit tests for the embedding wrapper (fake model, no download)."""

from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import EmbeddingError
from app.rag.embed_check import main as embed_check_main
from app.rag.embeddings import MAX_TEXT_CHARS, MAX_TEXTS_PER_CALL, SentenceTransformerEmbedder, cosine_similarity
from tests.rag_fakes import HashEmbedder


class FakeModel:
    """Looks like a SentenceTransformer: encode() returns a numpy array."""

    def __init__(self, width: int = 3) -> None:
        self.width = width
        self.calls: list[dict[str, Any]] = []

    def encode(self, texts: list[str], **kwargs: Any) -> np.ndarray:
        self.calls.append({"texts": list(texts), **kwargs})
        return np.array([[1.0, float(len(text)), 0.5][: self.width] for text in texts])


class Factory:
    """Counts how often the model is created."""

    def __init__(self, model: Any = None, error: Exception | None = None) -> None:
        self.model = model or FakeModel()
        self.error = error
        self.count = 0

    def __call__(self) -> Any:
        self.count += 1
        if self.error is not None:
            raise self.error
        return self.model


def make(factory: Factory, batch_size: int = 4) -> SentenceTransformerEmbedder:
    return SentenceTransformerEmbedder("some/model", "cpu", batch_size, model_factory=factory)


def test_model_is_not_loaded_until_needed() -> None:
    factory = Factory()
    embedder = make(factory)
    assert factory.count == 0
    assert embedder.model_name == "some/model"


def test_model_is_loaded_once_and_vectors_are_float_lists() -> None:
    factory = Factory()
    embedder = make(factory)
    docs = embedder.embed_documents(["one", "three"])
    query = embedder.embed_query("two")
    assert factory.count == 1
    assert docs == [[1.0, 3.0, 0.5], [1.0, 5.0, 0.5]]
    assert query == [1.0, 3.0, 0.5]
    assert all(type(value) is float for value in docs[0])


def test_encode_is_called_with_the_safe_settings() -> None:
    factory = Factory()
    make(factory, batch_size=8).embed_documents(["a"])
    call = factory.model.calls[0]
    assert call["batch_size"] == 8
    assert call["normalize_embeddings"] is True
    assert call["convert_to_numpy"] is True
    assert call["show_progress_bar"] is False


def test_empty_list_does_not_load_the_model() -> None:
    factory = Factory()
    assert make(factory).embed_documents([]) == []
    assert factory.count == 0


def test_dimension_is_measured_once() -> None:
    factory = Factory()
    embedder = make(factory)
    assert embedder.dimension == 3
    assert embedder.dimension == 3
    assert len(factory.model.calls) == 1


@pytest.mark.parametrize("texts", [[""], ["   "], [5], ["x" * (MAX_TEXT_CHARS + 1)], ["fine", ""]])
def test_invalid_texts_are_rejected_before_the_model_is_loaded(texts: list[Any]) -> None:
    factory = Factory()
    with pytest.raises(ValueError):
        make(factory).embed_documents(texts)
    assert factory.count == 0


def test_too_many_texts_are_rejected() -> None:
    with pytest.raises(ValueError):
        make(Factory()).embed_documents(["x"] * (MAX_TEXTS_PER_CALL + 1))


def test_a_failed_load_is_an_embedding_error_and_is_retried_next_time() -> None:
    factory = Factory(error=OSError("no internet"))
    embedder = make(factory)
    for _ in range(2):
        with pytest.raises(EmbeddingError, match="internet"):
            embedder.embed_query("hello")
    assert factory.count == 2


def test_a_failing_encode_is_an_embedding_error() -> None:
    class Broken:
        def encode(self, texts: list[str], **kwargs: Any) -> Any:
            raise RuntimeError("out of memory")

    with pytest.raises(EmbeddingError):
        make(Factory(model=Broken())).embed_query("hello")


def test_unusable_answers_are_rejected() -> None:
    class WrongCount:
        def encode(self, texts: list[str], **kwargs: Any) -> np.ndarray:
            return np.array([[1.0, 2.0]])

    class NotANumber:
        def encode(self, texts: list[str], **kwargs: Any) -> np.ndarray:
            return np.array([[float("nan"), 1.0] for _ in texts])

    with pytest.raises(EmbeddingError):
        make(Factory(model=WrongCount())).embed_documents(["a", "b"])
    with pytest.raises(EmbeddingError):
        make(Factory(model=NotANumber())).embed_query("a")


def test_cosine_similarity() -> None:
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine_similarity([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)
    assert cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0
    with pytest.raises(ValueError):
        cosine_similarity([1.0], [1.0, 2.0])
    with pytest.raises(ValueError):
        cosine_similarity([], [])


def test_hash_embedder_gives_similar_vectors_to_texts_with_shared_words() -> None:
    fake = HashEmbedder()
    pod, crash, cake = fake.embed_documents(
        ["pod keeps restarting", "pod restarting crashloopbackoff", "chocolate cake recipe"]
    )
    assert len(pod) == fake.dimension
    assert cosine_similarity(pod, crash) > cosine_similarity(pod, cake)
    assert cosine_similarity(pod, pod) == pytest.approx(1.0)
    assert fake.embed_query("pod keeps restarting") == pod


def test_settings_defaults_and_validation() -> None:
    settings = Settings(_env_file=None)
    assert settings.embedding_model == "sentence-transformers/all-MiniLM-L6-v2"
    assert settings.embedding_device == "cpu"
    assert settings.embedding_batch_size == 32
    for bad in [{"embedding_model": "bad model!"}, {"embedding_model": "../x/y/z"}, {"embedding_device": "gpu"}, {"embedding_batch_size": 0}]:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **bad)


def test_embed_check_needs_two_texts(capsys: pytest.CaptureFixture[str]) -> None:
    assert embed_check_main([]) == 2
    assert embed_check_main(["only one"]) == 2
    assert "usage" in capsys.readouterr().out