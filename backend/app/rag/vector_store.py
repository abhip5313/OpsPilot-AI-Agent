"""Persistent vector store for the knowledge base (ChromaDB, local files, no server).

Chunks are stored with the vectors OpsPilot computed itself (ChromaDB never downloads or
runs a model of its own) and are compared by cosine similarity. The name of the embedding
model is saved with the collection: vectors made by different models cannot be compared,
so opening a store with another model is refused until it is rebuilt with --reset.
Anonymous telemetry of ChromaDB is switched off.
"""

import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, TypeVar

import chromadb
from chromadb.config import Settings as ChromaSettings
from pydantic import BaseModel, Field

from app.core.exceptions import VectorStoreError
from app.rag.documents import Chunk

MAX_TOP_K = 20
UPSERT_BATCH = 500
PAGE_SIZE = 1000
_CATEGORY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

T = TypeVar("T")


class SearchHit(BaseModel):
    """One search result. score is the cosine similarity (1 = same meaning)."""

    chunk_id: str
    doc_id: str
    source: str
    title: str
    category: str
    heading: str
    index: int
    text: str
    score: float


class DocumentState(BaseModel):
    """What the store knows about one document."""

    doc_hash: str
    source: str
    chunks: int


class StoreStats(BaseModel):
    chunks: int
    documents: int
    categories: dict[str, int] = Field(default_factory=dict)  # category -> chunks
    embedding_model: str | None = None


class VectorStore(Protocol):
    """What the rest of OpsPilot may ask of the knowledge base."""

    def replace_document(self, doc_id: str, chunks: list[Chunk], embeddings: list[list[float]], doc_hash: str) -> None: ...

    def delete_documents(self, doc_ids: list[str]) -> None: ...

    def document_states(self) -> dict[str, DocumentState]: ...

    def search(self, query_embedding: list[float], top_k: int = 5, category: str | None = None) -> list[SearchHit]: ...

    def stats(self) -> StoreStats: ...

    def reset(self) -> None: ...


class ChromaVectorStore:
    """VectorStore built on a local ChromaDB folder."""

    def __init__(
        self,
        path: Path,
        embedding_model: str,
        collection_name: str = "knowledge",
        reset: bool = False,
    ) -> None:
        self._embedding_model = embedding_model
        self._collection_name = collection_name
        self._lock = threading.RLock()
        try:
            path.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(path), settings=ChromaSettings(anonymized_telemetry=False))
        except Exception as exc:
            raise VectorStoreError("Vector store could not be opened") from exc
        if reset:
            self._drop_collection()
        self._collection = self._open_collection()

    # ---- internals ----

    def _run(self, action: Callable[[], T]) -> T:
        try:
            with self._lock:
                return action()
        except VectorStoreError:
            raise
        except Exception as exc:
            raise VectorStoreError("Vector store operation failed") from exc

    def _collection_names(self) -> set[str]:
        return {getattr(item, "name", item) for item in self._client.list_collections()}

    def _drop_collection(self) -> None:
        def action() -> None:
            if self._collection_name in self._collection_names():
                self._client.delete_collection(self._collection_name)

        self._run(action)

    def _open_collection(self) -> Any:
        def action() -> Any:
            if self._collection_name in self._collection_names():
                collection = self._client.get_collection(self._collection_name, embedding_function=None)
                built_with = (collection.metadata or {}).get("embedding_model")
                if built_with != self._embedding_model:
                    raise VectorStoreError(
                        f"The knowledge base was built with embedding model {built_with!r}, not "
                        f"{self._embedding_model!r}. Rebuild it: python -m app.rag.ingest <folder> --reset"
                    )
                return collection
            return self._client.create_collection(
                self._collection_name,
                embedding_function=None,
                configuration={"hnsw": {"space": "cosine"}},
                metadata={"embedding_model": self._embedding_model},
            )

        return self._run(action)

    def _all_metadata(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = self._collection.get(include=["metadatas"], limit=PAGE_SIZE, offset=offset)
            metadatas = page["metadatas"] or []
            rows.extend(dict(item) for item in metadatas)
            if len(metadatas) < PAGE_SIZE:
                return rows
            offset += PAGE_SIZE

    # ---- VectorStore ----

    def replace_document(self, doc_id: str, chunks: list[Chunk], embeddings: list[list[float]], doc_hash: str) -> None:
        """Replace all stored chunks of one document by new ones (an empty list removes the document)."""
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings must have the same length")
        if any(chunk.doc_id != doc_id for chunk in chunks):
            raise ValueError("all chunks must belong to the document")
        if any(not vector for vector in embeddings):
            raise ValueError("embeddings must not be empty")

        def action() -> None:
            self._collection.delete(where={"doc_id": doc_id})
            for start in range(0, len(chunks), UPSERT_BATCH):
                batch = chunks[start : start + UPSERT_BATCH]
                self._collection.upsert(
                    ids=[chunk.chunk_id for chunk in batch],
                    embeddings=embeddings[start : start + UPSERT_BATCH],
                    documents=[chunk.text for chunk in batch],
                    metadatas=[
                        {
                            "doc_id": chunk.doc_id,
                            "source": chunk.source,
                            "title": chunk.title,
                            "category": chunk.category,
                            "heading": chunk.heading,
                            "index": chunk.index,
                            "doc_hash": doc_hash,
                        }
                        for chunk in batch
                    ],
                )

        self._run(action)

    def delete_documents(self, doc_ids: list[str]) -> None:
        """Remove every chunk of the given documents."""

        def action() -> None:
            for doc_id in doc_ids:
                self._collection.delete(where={"doc_id": doc_id})

        self._run(action)

    def document_states(self) -> dict[str, DocumentState]:
        """doc_id -> hash, source and number of stored chunks of every document."""

        def action() -> dict[str, DocumentState]:
            states: dict[str, DocumentState] = {}
            for meta in self._all_metadata():
                doc_id = str(meta.get("doc_id", ""))
                known = states.get(doc_id)
                if known is None:
                    states[doc_id] = DocumentState(
                        doc_hash=str(meta.get("doc_hash", "")), source=str(meta.get("source", "")), chunks=1
                    )
                else:
                    known.chunks += 1
            return states

        return self._run(action)

    def search(self, query_embedding: list[float], top_k: int = 5, category: str | None = None) -> list[SearchHit]:
        """The chunks closest in meaning to the query vector, best first.

        Raises:
            ValueError: top_k is not 1 to 20, the vector is empty or the category is invalid.
        """
        if not 1 <= top_k <= MAX_TOP_K:
            raise ValueError("top_k must be between 1 and 20")
        if not query_embedding:
            raise ValueError("query embedding must not be empty")
        if category is not None and not _CATEGORY.fullmatch(category):
            raise ValueError("invalid category")

        def action() -> list[SearchHit]:
            total = self._collection.count()
            if total == 0:
                return []
            result = self._collection.query(
                query_embeddings=[query_embedding],
                n_results=min(top_k, total),
                where={"category": category} if category else None,
                include=["documents", "metadatas", "distances"],
            )
            hits: list[SearchHit] = []
            for chunk_id, text, meta, distance in zip(
                result["ids"][0], result["documents"][0], result["metadatas"][0], result["distances"][0]
            ):
                hits.append(
                    SearchHit(
                        chunk_id=chunk_id,
                        doc_id=str(meta.get("doc_id", "")),
                        source=str(meta.get("source", "")),
                        title=str(meta.get("title", "")),
                        category=str(meta.get("category", "")),
                        heading=str(meta.get("heading", "")),
                        index=int(meta.get("index", 0)),
                        text=text,
                        score=max(-1.0, min(1.0, 1.0 - float(distance))),
                    )
                )
            return sorted(hits, key=lambda hit: hit.score, reverse=True)

        return self._run(action)

    def stats(self) -> StoreStats:
        def action() -> StoreStats:
            rows = self._all_metadata()
            categories: dict[str, int] = {}
            for meta in rows:
                name = str(meta.get("category", ""))
                categories[name] = categories.get(name, 0) + 1
            return StoreStats(
                chunks=len(rows),
                documents=len({str(meta.get("doc_id", "")) for meta in rows}),
                categories=dict(sorted(categories.items())),
                embedding_model=self._embedding_model,
            )

        return self._run(action)

    def reset(self) -> None:
        """Delete everything. The knowledge base can be rebuilt from the files at any time."""
        self._drop_collection()
        self._collection = self._open_collection()