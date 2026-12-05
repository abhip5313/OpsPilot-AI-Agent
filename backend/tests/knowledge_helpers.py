"""Helpers for the knowledge search tests: a small knowledge folder ingested with the fake embedder."""

from pathlib import Path

from app.rag.ingest import ingest_folder
from app.rag.vector_store import ChromaVectorStore
from tests.rag_fakes import HashEmbedder

FILES = {
    "kubernetes/oom.md": "# OOMKilled\n\nThe container used more memory than its limit and was killed with exit code 137.\n",
    "kubernetes/crash.md": "# CrashLoopBackOff\n\nThe container starts and exits again and again, so Kubernetes waits before restarting it.\n",
    "docker/image.md": "# ImagePullBackOff\n\nThe image cannot be pulled because the name is wrong or the registry needs credentials.\n",
}


def build_store(
    tmp_path: Path, extra: dict[str, str] | None = None, max_chars: int = 1000, overlap: int = 150
) -> ChromaVectorStore:
    """Write the guides to tmp_path/knowledge and ingest them into a ChromaDB folder in tmp_path/chroma."""
    root = tmp_path / "knowledge"
    for name, text in {**FILES, **(extra or {})}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    store = ChromaVectorStore(tmp_path / "chroma", HashEmbedder.model_name)
    ingest_folder(root, store, HashEmbedder(), max_chars, overlap)
    return store