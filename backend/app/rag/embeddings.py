"""Text embeddings for the knowledge base (Sentence Transformers, runs locally on CPU).

An embedding is a list of numbers that describes the meaning of a text. Texts with a
similar meaning get similar vectors. The vectors are normalized, so the cosine
similarity of two texts is simply the dot product of their vectors.

The model is loaded on first use (not at import or startup), so the API and the unit
tests stay fast. It never runs code from the model repository (trust_remote_code=False).
"""

import math
import threading
from collections.abc import Callable
from typing import Any, Protocol

from app.core.exceptions import EmbeddingError

MAX_TEXTS_PER_CALL = 1000
MAX_TEXT_CHARS = 10_000
_PROBE_TEXT = "dimension probe"


class Embedder(Protocol):
    """What the rest of OpsPilot may ask of an embedding model."""

    @property
    def model_name(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two vectors (-1 to 1)."""
    if len(a) != len(b) or not a:
        raise ValueError("vectors must have the same non-zero length")
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


class SentenceTransformerEmbedder:
    """Embedder built on the sentence-transformers library."""

    def __init__(
        self,
        model_name: str = "sentence-transformers/all-MiniLM-L6-v2",
        device: str = "cpu",
        batch_size: int = 32,
        model_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._model_name = model_name
        self._device = device
        self._batch_size = batch_size
        # model_factory lets tests inject a fake model; by default the real one is created on first use.
        self._model_factory = model_factory or self._load_real_model
        self._model: Any = None
        self._dimension: int | None = None
        self._lock = threading.Lock()

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            # Measuring one vector works for every sentence-transformers version.
            self._dimension = len(self._encode([_PROBE_TEXT])[0])
        return self._dimension

    def _load_real_model(self) -> Any:
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(self._model_name, device=self._device, trust_remote_code=False)

    def _load(self) -> Any:
        with self._lock:
            if self._model is None:
                try:
                    self._model = self._model_factory()
                except Exception as exc:
                    raise EmbeddingError(
                        "Embedding model could not be loaded (the first run needs internet to download it)"
                    ) from exc
            return self._model

    @staticmethod
    def _validate(texts: list[str]) -> None:
        if len(texts) > MAX_TEXTS_PER_CALL:
            raise ValueError("too many texts")
        for text in texts:
            if not isinstance(text, str) or not text.strip():
                raise ValueError("every text must be a non-empty string")
            if len(text) > MAX_TEXT_CHARS:
                raise ValueError("text is too long")

    def _encode(self, texts: list[str]) -> list[list[float]]:
        self._validate(texts)
        model = self._load()
        try:
            raw = model.encode(
                texts,
                batch_size=self._batch_size,
                show_progress_bar=False,
                convert_to_numpy=True,
                normalize_embeddings=True,
            )
            vectors = [[float(value) for value in row] for row in raw.tolist()]
        except Exception as exc:
            raise EmbeddingError("Embedding failed") from exc
        if len(vectors) != len(texts) or any(not row or not all(math.isfinite(v) for v in row) for row in vectors):
            raise EmbeddingError("Embedding model returned an unusable answer")
        return vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed several texts. An empty list returns an empty list without loading the model."""
        if not texts:
            return []
        return self._encode(texts)

    def embed_query(self, text: str) -> list[float]:
        """Embed one search question."""
        return self._encode([text])[0]