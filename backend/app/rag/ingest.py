r"""Build the knowledge base: read a folder, cut it into chunks, embed them, store them.

    python -m app.rag.ingest ..\knowledge              # add new and changed files
    python -m app.rag.ingest ..\knowledge --prune      # also remove files that no longer exist
    python -m app.rag.ingest ..\knowledge --reset      # rebuild from scratch (needed after changing the model)
    python -m app.rag.ingest --stats                   # what is stored

Ingesting the same folder again is safe: a file whose content (and chunk settings) did not change
is not embedded again, and a changed file replaces its old chunks, so nothing is duplicated.
The old chunks of a file are only removed after the new ones were embedded successfully.
"""

import argparse
import hashlib
import sys
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field

from app.core.config import Settings
from app.core.exceptions import EmbeddingError, VectorStoreError
from app.rag.chunker import chunk_document, chunk_documents
from app.rag.documents import Chunk, Document
from app.rag.embeddings import Embedder
from app.rag.factory import build_embedder, build_vector_store
from app.rag.loader import load_documents
from app.rag.vector_store import VectorStore

EMBED_BATCH = 64


class IngestReport(BaseModel):
    documents_found: int
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    stale: int = 0  # stored documents whose file no longer exists
    removed: int = 0  # stale documents that were removed (only with prune)
    chunks_written: int = 0
    skipped: list[str] = Field(default_factory=list)  # "<source>: <reason>"


def fingerprint(document: Document, max_chars: int, overlap_chars: int) -> str:
    """Changes whenever the text, title, category or chunk settings change."""
    material = f"{max_chars}|{overlap_chars}|{document.category}|{document.title}|{document.text}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _embed(embedder: Embedder, chunks: list[Chunk]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(chunks), EMBED_BATCH):
        batch = chunks[start : start + EMBED_BATCH]
        vectors.extend(embedder.embed_documents([chunk.embedding_text() for chunk in batch]))
    return vectors


def ingest_folder(
    folder: Path,
    store: VectorStore,
    embedder: Embedder,
    max_chars: int = 1000,
    overlap_chars: int = 150,
    prune: bool = False,
    progress: Callable[[str], None] | None = None,
) -> IngestReport:
    """Bring the store in line with the files of a folder.

    Raises:
        NotADirectoryError: folder does not exist.
        ValueError: invalid chunk settings.
        EmbeddingError / VectorStoreError: the model or the store failed (old data of that file is kept).
    """
    chunk_documents([], max_chars, overlap_chars)  # check the settings before doing any work
    loaded = load_documents(folder)
    stored = store.document_states()
    report = IngestReport(
        documents_found=len(loaded.documents),
        skipped=[f"{item.source}: {item.reason}" for item in loaded.skipped],
    )
    say = progress or (lambda message: None)

    found_ids: set[str] = set()
    for document in loaded.documents:
        found_ids.add(document.doc_id)
        digest = fingerprint(document, max_chars, overlap_chars)
        known = stored.get(document.doc_id)
        if known is not None and known.doc_hash == digest:
            report.unchanged += 1
            continue

        chunks = chunk_document(document, max_chars, overlap_chars)
        if not chunks:
            if known is not None:
                store.delete_documents([document.doc_id])
            report.skipped.append(f"{document.source}: no usable text")
            continue

        vectors = _embed(embedder, chunks)  # may raise: the old chunks are still untouched then
        store.replace_document(document.doc_id, chunks, vectors, digest)
        report.chunks_written += len(chunks)
        if known is None:
            report.added += 1
            say(f"added    {document.source} ({len(chunks)} chunks)")
        else:
            report.updated += 1
            say(f"updated  {document.source} ({len(chunks)} chunks)")

    stale_ids = [doc_id for doc_id in stored if doc_id not in found_ids]
    report.stale = len(stale_ids)
    if prune and stale_ids:
        store.delete_documents(stale_ids)
        report.removed = len(stale_ids)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.rag.ingest", description="Build or update the knowledge base.")
    parser.add_argument("folder", nargs="?", type=Path, help="folder with .md / .txt files")
    parser.add_argument("--reset", action="store_true", help="delete the stored knowledge base first")
    parser.add_argument("--prune", action="store_true", help="remove stored documents whose file no longer exists")
    parser.add_argument("--stats", action="store_true", help="show what is stored and stop")
    parser.add_argument("--max-chars", type=int, default=None)
    parser.add_argument("--overlap", type=int, default=None)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.folder is None and not (args.stats or args.reset):
        parser.print_usage()
        return 2

    settings = Settings()
    max_chars = args.max_chars if args.max_chars is not None else settings.rag_chunk_max_chars
    overlap = args.overlap if args.overlap is not None else settings.rag_chunk_overlap_chars
    try:
        store = build_vector_store(settings, reset=args.reset)
        if args.reset:
            print("knowledge base reset")
        if args.folder is not None:
            embedder = build_embedder(settings)
            print(f"ingesting {args.folder} with {settings.embedding_model} (the first run downloads the model) ...")
            report = ingest_folder(args.folder, store, embedder, max_chars, overlap, args.prune, progress=print)
            print(
                f"documents: {report.documents_found}   added: {report.added}   updated: {report.updated}   "
                f"unchanged: {report.unchanged}   chunks written: {report.chunks_written}"
            )
            for item in report.skipped:
                print(f"  skipped {item}")
            if report.stale:
                action = "removed" if args.prune else "kept (use --prune to remove them)"
                print(f"stored documents without a file: {report.stale}, {action}")
        stats = store.stats()
        print(f"stored: {stats.chunks} chunks in {stats.documents} documents   model: {stats.embedding_model}")
        for category, count in stats.categories.items():
            print(f"  {category}: {count} chunks")
    except (NotADirectoryError, ValueError, EmbeddingError, VectorStoreError) as exc:
        print(f"error: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())