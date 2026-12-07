"""Shared test setup."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolated_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test gets its own empty database file, so a test never touches data/opspilot.db."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'opspilot-test.db').as_posix()}")