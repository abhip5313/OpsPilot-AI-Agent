r"""Ask the knowledge base a question and see the closest chunks (a developer tool, nothing is changed).

    python -m app.rag.ask "why was my container killed for using too much memory"
    python -m app.rag.ask "image cannot be pulled" --top-k 3 --category docker
"""

import argparse
import sys

from app.core.config import Settings
from app.core.exceptions import EmbeddingError, VectorStoreError
from app.rag.factory import build_embedder, build_vector_store

PREVIEW_CHARS = 200


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.rag.ask", description="Search the knowledge base.")
    parser.add_argument("question", help="what you want to know")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--category", default=None)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    settings = Settings()
    try:
        store = build_vector_store(settings)
        if store.stats().chunks == 0:
            print("The knowledge base is empty. Build it first: python -m app.rag.ingest <folder>")
            return 1
        hits = store.search(build_embedder(settings).embed_query(args.question), args.top_k, args.category)
    except (ValueError, EmbeddingError, VectorStoreError) as exc:
        print(f"error: {exc}")
        return 1
    if not hits:
        print("no matching chunks")
        return 0
    for number, hit in enumerate(hits, start=1):
        preview = " ".join(hit.text.split())[:PREVIEW_CHARS]
        print(f"{number}. score {hit.score:.3f}  {hit.source} | {hit.heading or hit.title}\n   {preview}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())