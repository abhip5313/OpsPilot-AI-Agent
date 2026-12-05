"""Unit tests for the choice of the conversation store (short-term agent memory)."""

import sys
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import MemorySaver
from pydantic import ValidationError

from app.agent.checkpoint import build_checkpointer
from app.agent.graph import build_agent_graph
from app.agent.runner import run_agent_turn
from app.core.config import Settings
from app.core.exceptions import LLMConfigurationError
from tests.fakes import RecordingFakeModel


def test_memory_is_the_default() -> None:
    assert Settings(_env_file=None).checkpoint_backend == "memory"
    assert isinstance(build_checkpointer(Settings(_env_file=None)), MemorySaver)


def test_unknown_backends_are_refused() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, checkpoint_backend="redis")  # type: ignore[arg-type]


def test_sqlite_without_the_package_says_what_to_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "langgraph.checkpoint.sqlite", None)
    settings = Settings(_env_file=None, checkpoint_backend="sqlite", checkpoint_path=str(tmp_path / "agent.db"))
    with pytest.raises(LLMConfigurationError, match="langgraph-checkpoint-sqlite"):
        build_checkpointer(settings)


def test_a_conversation_survives_a_restart_with_sqlite(tmp_path: Path) -> None:
    pytest.importorskip("langgraph.checkpoint.sqlite")
    settings = Settings(_env_file=None, checkpoint_backend="sqlite", checkpoint_path=str(tmp_path / "memory" / "agent.db"))

    first_saver = build_checkpointer(settings)
    first = build_agent_graph(RecordingFakeModel(reply="Hello Sam"), checkpointer=first_saver)
    run_agent_turn(first, "my name is Sam", "thread-1")
    first_saver.conn.close()  # type: ignore[attr-defined]

    second_saver = build_checkpointer(settings)
    model = RecordingFakeModel(reply="You are Sam")
    second = build_agent_graph(model, checkpointer=second_saver)
    run_agent_turn(second, "what is my name?", "thread-1")
    seen = " ".join(str(message.content) for message in model.received[-1])
    second_saver.conn.close()  # type: ignore[attr-defined]
    assert "my name is Sam" in seen and "what is my name?" in seen