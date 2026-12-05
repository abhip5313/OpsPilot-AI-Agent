"""Unit tests for the ChromaDB vector store (real ChromaDB in a temporary folder, fake embedder)."""

from pathlib import Path

import pytest

from app.core.exceptions import VectorStoreError
from app.rag.documents import Chunk
from app.rag.vector_store import ChromaVectorStore
from tests.rag_fakes import HashEmbedder

EMBEDDER = HashEmbedder()

TEXTS = {
    "oom": ("kubernetes", "OOMKilled", "the container used more memory than its limit and was killed with exit code 137"),
    "crash": ("kubernetes", "CrashLoopBackOff", "the container starts and exits again and again so kubernetes waits before restarting"),
    "image": ("docker", "ImagePullBackOff", "the image cannot be pulled because the name is wrong or the registry needs credentials"),
}


def make_chunks(doc_id: str, keys: list[str]) -> list[Chunk]:
    chunks = []
    for index, key in enumerate(keys):
        category, heading, text = TEXTS[key]
        chunks.append(
            Chunk(chunk_id=f"{doc_id}:{index:04d}", doc_id=doc_id, source=f"{category}/{doc_id}.md", title=doc_id,
                  category=category, heading=heading, index=index, text=text)
        )
    return chunks


def put(store: ChromaVectorStore, doc_id: str, keys: list[str], doc_hash: str = "h1") -> None:
    chunks = make_chunks(doc_id, keys)
    store.replace_document(doc_id, chunks, EMBEDDER.embed_documents([c.embedding_text() for c in chunks]), doc_hash)


@pytest.fixture
def store(tmp_path: Path) -> ChromaVectorStore:
    return ChromaVectorStore(tmp_path / "chroma", EMBEDDER.model_name)


def ask(store: ChromaVectorStore, question: str, **kwargs: object):  # type: ignore[no-untyped-def]
    return store.search(EMBEDDER.embed_query(question), **kwargs)  # type: ignore[arg-type]


def test_search_ranks_the_closest_chunk_first_and_returns_all_fields(store: ChromaVectorStore) -> None:
    put(store, "pods", ["oom", "crash"])
    put(store, "images", ["image"])
    hits = ask(store, "container killed because memory limit exit code 137", top_k=3)
    assert [h.heading for h in hits][0] == "OOMKilled"
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)
    assert all(-1.0 <= h.score <= 1.0 for h in hits)
    top = hits[0]
    assert (top.doc_id, top.source, top.category, top.index) == ("pods", "kubernetes/pods.md", "kubernetes", 0)
    assert "exit code 137" in top.text


def test_category_filter_and_top_k(store: ChromaVectorStore) -> None:
    put(store, "pods", ["oom", "crash"])
    put(store, "images", ["image"])
    assert {h.category for h in ask(store, "container", top_k=10, category="docker")} == {"docker"}
    assert len(ask(store, "container", top_k=1)) == 1
    assert len(ask(store, "container", top_k=20)) == 3
    assert ask(store, "container", category="terraform") == []


def test_searching_an_empty_store_returns_nothing(store: ChromaVectorStore) -> None:
    assert ask(store, "anything") == []


@pytest.mark.parametrize("kwargs", [{"top_k": 0}, {"top_k": 21}, {"category": "Bad Category"}, {"category": "../x"}])
def test_invalid_search_input(store: ChromaVectorStore, kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        ask(store, "x", **kwargs)
    with pytest.raises(ValueError):
        store.search([], top_k=3)


def test_replacing_a_document_removes_its_old_chunks(store: ChromaVectorStore) -> None:
    put(store, "pods", ["oom", "crash"], "h1")
    put(store, "pods", ["image"], "h2")
    stats = store.stats()
    assert (stats.chunks, stats.documents) == (1, 1)
    assert store.document_states()["pods"].doc_hash == "h2"
    assert ask(store, "memory limit exit code 137", top_k=5)[0].heading == "ImagePullBackOff"


def test_delete_documents_and_stats(store: ChromaVectorStore) -> None:
    put(store, "pods", ["oom", "crash"])
    put(store, "images", ["image"])
    assert store.stats().categories == {"docker": 1, "kubernetes": 2}
    store.delete_documents(["pods", "does-not-exist"])
    stats = store.stats()
    assert (stats.chunks, stats.documents, stats.embedding_model) == (1, 1, "hash-embedder")
    assert list(store.document_states()) == ["images"]


def test_document_states_count_chunks_and_keep_source(store: ChromaVectorStore) -> None:
    put(store, "pods", ["oom", "crash"], "abc")
    state = store.document_states()["pods"]
    assert (state.doc_hash, state.source, state.chunks) == ("abc", "kubernetes/pods.md", 2)


def test_data_survives_reopening(tmp_path: Path) -> None:
    first = ChromaVectorStore(tmp_path / "chroma", EMBEDDER.model_name)
    put(first, "pods", ["oom"])
    second = ChromaVectorStore(tmp_path / "chroma", EMBEDDER.model_name)
    assert second.stats().chunks == 1
    assert ask(second, "memory limit")[0].heading == "OOMKilled"


def test_another_embedding_model_is_refused_until_reset(tmp_path: Path) -> None:
    path = tmp_path / "chroma"
    put(ChromaVectorStore(path, "model-a"), "pods", ["oom"])
    with pytest.raises(VectorStoreError, match="--reset"):
        ChromaVectorStore(path, "model-b")
    rebuilt = ChromaVectorStore(path, "model-b", reset=True)
    assert rebuilt.stats().chunks == 0
    assert rebuilt.stats().embedding_model == "model-b"


def test_reset_empties_the_store(store: ChromaVectorStore) -> None:
    put(store, "pods", ["oom"])
    store.reset()
    assert store.stats().chunks == 0
    put(store, "pods", ["oom"])
    assert store.stats().chunks == 1


def test_wrong_vector_size_is_a_store_error(store: ChromaVectorStore) -> None:
    put(store, "pods", ["oom"])
    chunks = make_chunks("images", ["image"])
    with pytest.raises(VectorStoreError):
        store.replace_document("images", chunks, [[1.0, 0.0]], "h")


def test_invalid_replace_input(store: ChromaVectorStore) -> None:
    chunks = make_chunks("pods", ["oom", "crash"])
    with pytest.raises(ValueError):
        store.replace_document("pods", chunks, [[1.0]], "h")
    with pytest.raises(ValueError):
        store.replace_document("other", chunks, [[1.0], [1.0]], "h")
    with pytest.raises(ValueError):
        store.replace_document("pods", chunks, [[1.0], []], "h")
    assert store.stats().chunks == 0


def test_an_empty_chunk_list_removes_the_document(store: ChromaVectorStore) -> None:
    put(store, "pods", ["oom"])
    store.replace_document("pods", [], [], "h")
    assert store.stats().chunks == 0