"""Check that the embedding model works and see how similar texts are.

    python -m app.rag.embed_check "pod keeps restarting" "CrashLoopBackOff container restarts" "chocolate cake recipe"

The first text is compared with all the others. The first run downloads the model.
"""

import sys

from app.core.config import Settings
from app.core.exceptions import EmbeddingError
from app.rag.embeddings import SentenceTransformerEmbedder, cosine_similarity


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 2:
        print('usage: python -m app.rag.embed_check "first text" "second text" ["more texts" ...]')
        return 2
    settings = Settings()
    embedder = SentenceTransformerEmbedder(
        settings.embedding_model, settings.embedding_device, settings.embedding_batch_size
    )
    try:
        print(f"loading {settings.embedding_model} (the first run downloads it) ...")
        vectors = embedder.embed_documents(args)
        print(f"model: {embedder.model_name}")
        print(f"dimension: {embedder.dimension}")
    except (EmbeddingError, ValueError) as exc:
        print(f"error: {exc}")
        return 1
    for text, vector in zip(args[1:], vectors[1:]):
        print(f"similarity {cosine_similarity(vectors[0], vector):.3f}  {args[0]!r} vs {text!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())