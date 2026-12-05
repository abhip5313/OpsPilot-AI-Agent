"""The knowledge base as the application uses it: opened on first use, not at startup.

Opening the vector store and loading the embedding model are slow and can fail (the model may need a
download, the store may have been built with another model). Doing it lazily keeps the API start fast
and lets every other endpoint work even when the knowledge base is not ready. A failed attempt is not
remembered: the next request tries again.
"""

import threading

from app.core.config import Settings
from app.rag.embeddings import Embedder
from app.rag.factory import build_embedder, build_vector_store
from app.rag.search import DEFAULT_MIN_SCORE, DEFAULT_TOP_K, SearchResult, search_knowledge
from app.rag.vector_store import StoreStats, VectorStore


class KnowledgeService:
    """Search and statistics of the knowledge base (store and embedder may be supplied by tests)."""

    def __init__(self, settings: Settings, store: VectorStore | None = None, embedder: Embedder | None = None) -> None:
        self._settings = settings
        self._store = store
        self._embedder = embedder
        self._lock = threading.Lock()

    def _get_store(self) -> VectorStore:
        with self._lock:
            if self._store is None:
                self._store = build_vector_store(self._settings)
            return self._store

    def _get_embedder(self) -> Embedder:
        with self._lock:
            if self._embedder is None:
                self._embedder = build_embedder(self._settings)
            return self._embedder

    def search(
        self,
        query: str,
        top_k: int = DEFAULT_TOP_K,
        category: str | None = None,
        min_score: float = DEFAULT_MIN_SCORE,
    ) -> SearchResult:
        store = self._get_store()  # first: a store of another model must fail before the model is loaded
        embedder = self._get_embedder()
        return search_knowledge(store, embedder, query, top_k, category, min_score)

    def stats(self) -> StoreStats:
        return self._get_store().stats()