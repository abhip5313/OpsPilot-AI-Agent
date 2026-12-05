"""Build the embedder and the vector store from the settings (used by the commands and the API)."""

from pathlib import Path

from app.core.config import Settings
from app.rag.embeddings import Embedder
from app.rag.vector_store import ChromaVectorStore


def build_embedder(settings: Settings) -> Embedder:
    """The embedding model of the settings. It is only loaded when it is first used."""
    from app.rag.embeddings import SentenceTransformerEmbedder

    return SentenceTransformerEmbedder(settings.embedding_model, settings.embedding_device, settings.embedding_batch_size)


def build_vector_store(settings: Settings, reset: bool = False) -> ChromaVectorStore:
    """The local knowledge base (ChromaDB folder) of the settings."""
    return ChromaVectorStore(
        Path(settings.vector_store_path), settings.embedding_model, settings.vector_collection, reset=reset
    )