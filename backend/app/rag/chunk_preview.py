r"""Show how a folder of knowledge files is loaded and cut into chunks (nothing is stored).

    python -m app.rag.chunk_preview ..\docs
    python -m app.rag.chunk_preview ..\knowledge --max-chars 800 --overlap 100 --show 5
"""

import argparse
import sys
from pathlib import Path

from app.rag.chunker import DEFAULT_MAX_CHARS, DEFAULT_OVERLAP_CHARS, chunk_documents
from app.rag.loader import load_documents

PREVIEW_CHARS = 160


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.rag.chunk_preview", description=__doc__.split("\n")[0])
    parser.add_argument("folder", type=Path, help="folder with .md / .txt files")
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    parser.add_argument("--overlap", type=int, default=DEFAULT_OVERLAP_CHARS)
    parser.add_argument("--show", type=int, default=3, help="how many chunks to print (default 3)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    try:
        loaded = load_documents(args.folder)
        chunks = chunk_documents(loaded.documents, args.max_chars, args.overlap)
    except (NotADirectoryError, ValueError) as exc:
        print(f"error: {exc}")
        return 1

    print(f"documents: {len(loaded.documents)}   skipped: {len(loaded.skipped)}   chunks: {len(chunks)}")
    for skipped in loaded.skipped:
        print(f"  skipped {skipped.source}: {skipped.reason}")
    if chunks:
        sizes = [len(chunk.text) for chunk in chunks]
        print(f"chunk size: smallest {min(sizes)}, average {sum(sizes) // len(sizes)}, largest {max(sizes)}")
    for chunk in chunks[: max(args.show, 0)]:
        preview = " ".join(chunk.text.split())[:PREVIEW_CHARS]
        print(f"- {chunk.source} | {chunk.heading or '(no heading)'} | {len(chunk.text)} chars\n    {preview}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())