"""Unit tests for knowledge ingestion and the ingest/ask commands (fake embedder, real ChromaDB in a temp folder)."""

from pathlib import Path

import pytest

from app.core.exceptions import EmbeddingError
from app.rag import ingest as ingest_module
from app.rag.ingest import ingest_folder, main
from app.rag.vector_store import ChromaVectorStore
from tests.rag_fakes import HashEmbedder

OOM = "# OOMKilled\n\nThe container used more memory than its limit and was killed with exit code 137.\n"
CRASH = "# CrashLoopBackOff\n\nThe container starts and exits again and again, so Kubernetes waits before restarting it.\n"
IMAGE = "# ImagePullBackOff\n\nThe image cannot be pulled because the name is wrong or the registry needs credentials.\n"


class CountingEmbedder(HashEmbedder):
    def __init__(self) -> None:
        self.documents = 0
        self.fail = False

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.fail:
            raise EmbeddingError("model failed")
        self.documents += len(texts)
        return super().embed_documents(texts)


@pytest.fixture
def knowledge(tmp_path: Path) -> Path:
    root = tmp_path / "knowledge"
    (root / "kubernetes").mkdir(parents=True)
    (root / "docker").mkdir()
    (root / "kubernetes" / "oom.md").write_text(OOM, encoding="utf-8")
    (root / "kubernetes" / "crash.md").write_text(CRASH, encoding="utf-8")
    (root / "docker" / "image.md").write_text(IMAGE, encoding="utf-8")
    return root


@pytest.fixture
def store(tmp_path: Path) -> ChromaVectorStore:
    return ChromaVectorStore(tmp_path / "chroma", HashEmbedder.model_name)


def test_first_ingest_adds_everything_and_search_finds_it(knowledge: Path, store: ChromaVectorStore) -> None:
    embedder = CountingEmbedder()
    report = ingest_folder(knowledge, store, embedder)
    assert (report.documents_found, report.added, report.updated, report.unchanged) == (3, 3, 0, 0)
    assert report.chunks_written == 3 and store.stats().chunks == 3
    hit = store.search(embedder.embed_query("memory limit exit code 137"), top_k=1)[0]
    assert (hit.source, hit.heading) == ("kubernetes/oom.md", "OOMKilled")


def test_ingesting_again_changes_nothing_and_embeds_nothing(knowledge: Path, store: ChromaVectorStore) -> None:
    embedder = CountingEmbedder()
    ingest_folder(knowledge, store, embedder)
    before = embedder.documents
    report = ingest_folder(knowledge, store, embedder)
    assert (report.added, report.updated, report.unchanged, report.chunks_written) == (0, 0, 3, 0)
    assert embedder.documents == before
    assert store.stats().chunks == 3


def test_a_changed_file_replaces_its_old_chunks(knowledge: Path, store: ChromaVectorStore) -> None:
    embedder = CountingEmbedder()
    ingest_folder(knowledge, store, embedder)
    (knowledge / "kubernetes" / "oom.md").write_text("# OOMKilled\n\nRaise the memory limit of the deployment to fix this.\n", encoding="utf-8")
    messages: list[str] = []
    report = ingest_folder(knowledge, store, embedder, progress=messages.append)
    assert (report.added, report.updated, report.unchanged) == (0, 1, 2)
    assert messages == ["updated  kubernetes/oom.md (1 chunks)"]
    assert store.stats().chunks == 3
    texts = [h.text for h in store.search(embedder.embed_query("memory limit"), top_k=5)]
    assert not any("exit code 137" in text for text in texts)
    assert any("Raise the memory limit" in text for text in texts)


def test_changing_the_chunk_settings_reingests(knowledge: Path, store: ChromaVectorStore) -> None:
    embedder = CountingEmbedder()
    ingest_folder(knowledge, store, embedder, max_chars=1000)
    report = ingest_folder(knowledge, store, embedder, max_chars=800)
    assert report.updated == 3


def test_deleted_files_are_reported_and_only_removed_with_prune(knowledge: Path, store: ChromaVectorStore) -> None:
    embedder = CountingEmbedder()
    ingest_folder(knowledge, store, embedder)
    (knowledge / "docker" / "image.md").unlink()
    kept = ingest_folder(knowledge, store, embedder)
    assert (kept.stale, kept.removed) == (1, 0) and store.stats().chunks == 3
    pruned = ingest_folder(knowledge, store, embedder, prune=True)
    assert (pruned.stale, pruned.removed) == (1, 1) and store.stats().chunks == 2
    assert "docker" not in store.stats().categories


def test_files_without_usable_text_are_skipped_and_reported(knowledge: Path, store: ChromaVectorStore) -> None:
    (knowledge / "tiny.md").write_text("# Tiny\n\nok\n", encoding="utf-8")
    (knowledge / "bad.md").write_bytes(b"\xff\xfe\x00")
    report = ingest_folder(knowledge, store, CountingEmbedder())
    assert "tiny.md: no usable text" in report.skipped
    assert "bad.md: not valid UTF-8" in report.skipped
    assert report.added == 3


def test_a_failing_model_keeps_the_old_chunks(knowledge: Path, store: ChromaVectorStore) -> None:
    embedder = CountingEmbedder()
    ingest_folder(knowledge, store, embedder)
    (knowledge / "kubernetes" / "oom.md").write_text("# OOMKilled\n\nCompletely new text about memory limits and kills.\n", encoding="utf-8")
    embedder.fail = True
    with pytest.raises(EmbeddingError):
        ingest_folder(knowledge, store, embedder)
    assert store.stats().chunks == 3
    embedder.fail = False
    assert any("exit code 137" in h.text for h in store.search(embedder.embed_query("exit code 137"), top_k=3))


def test_invalid_settings_and_missing_folder_do_nothing(knowledge: Path, store: ChromaVectorStore, tmp_path: Path) -> None:
    embedder = CountingEmbedder()
    with pytest.raises(ValueError):
        ingest_folder(knowledge, store, embedder, max_chars=50)
    with pytest.raises(NotADirectoryError):
        ingest_folder(tmp_path / "nope", store, embedder)
    assert embedder.documents == 0 and store.stats().chunks == 0


# ---------------- command line ----------------

@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VECTOR_STORE_PATH", str(tmp_path / "cli-chroma"))
    monkeypatch.setenv("EMBEDDING_MODEL", HashEmbedder.model_name)
    monkeypatch.setattr(ingest_module, "build_embedder", lambda settings: HashEmbedder())


def test_cli_ingests_shows_stats_prunes_and_resets(knowledge: Path, cli: None, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(knowledge)]) == 0
    out = capsys.readouterr().out
    assert "documents: 3   added: 3" in out and "stored: 3 chunks in 3 documents" in out
    assert "kubernetes: 2 chunks" in out and "docker: 1 chunks" in out

    assert main([str(knowledge)]) == 0
    assert "unchanged: 3" in capsys.readouterr().out

    (knowledge / "docker" / "image.md").unlink()
    assert main([str(knowledge)]) == 0
    assert "use --prune" in capsys.readouterr().out
    assert main([str(knowledge), "--prune"]) == 0
    assert "stored: 2 chunks in 2 documents" in capsys.readouterr().out

    assert main(["--stats"]) == 0
    assert "stored: 2 chunks" in capsys.readouterr().out
    assert main(["--reset"]) == 0
    out = capsys.readouterr().out
    assert "knowledge base reset" in out and "stored: 0 chunks" in out


def test_cli_errors_are_printed(knowledge: Path, cli: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert main([str(tmp_path / "nope")]) == 1
    assert main([str(knowledge), "--max-chars", "50"]) == 1
    out = capsys.readouterr().out
    assert out.count("error:") == 2


def test_ask_shows_the_closest_chunk_first(knowledge: Path, cli: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from app.rag import ask as ask_module

    monkeypatch.setattr(ask_module, "build_embedder", lambda settings: HashEmbedder())
    assert ask_module.main(["memory limit exit code"]) == 1  # nothing ingested yet
    assert "knowledge base is empty" in capsys.readouterr().out

    assert main([str(knowledge)]) == 0
    capsys.readouterr()
    assert ask_module.main(["container killed memory limit exit code 137", "--top-k", "2"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("1. score") and "kubernetes/oom.md | OOMKilled" in out.splitlines()[0]
    assert "2. score" in out

    assert ask_module.main(["image registry", "--category", "docker", "--top-k", "5"]) == 0
    out = capsys.readouterr().out
    assert "docker/image.md" in out and "kubernetes/" not in out
    assert ask_module.main(["x", "--top-k", "0"]) == 1
    assert "error:" in capsys.readouterr().out