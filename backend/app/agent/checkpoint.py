"""Where the agent keeps its conversations (short-term memory): in RAM or in a local SQLite file."""

import sqlite3
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver

from app.core.config import Settings
from app.core.exceptions import LLMConfigurationError


def build_checkpointer(settings: Settings) -> BaseCheckpointSaver:
    """The conversation store chosen by CHECKPOINT_BACKEND.

    memory: conversations are lost when the server restarts (the default).
    sqlite: conversations are saved in CHECKPOINT_PATH and survive restarts. The file is not encrypted.

    Raises:
        LLMConfigurationError: sqlite is selected but the langgraph-checkpoint-sqlite package is not installed.
    """
    if settings.checkpoint_backend == "memory":
        return MemorySaver()
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError as exc:
        raise LLMConfigurationError(
            'CHECKPOINT_BACKEND=sqlite needs the package: pip install "langgraph-checkpoint-sqlite>=2.0"'
        ) from exc
    path = Path(settings.checkpoint_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(str(path), check_same_thread=False))