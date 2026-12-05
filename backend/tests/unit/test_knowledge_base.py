"""The knowledge/ folder of the project: every guide must be loadable, well formed and chunk-friendly."""

from pathlib import Path

import pytest

from app.rag.chunker import chunk_documents
from app.rag.loader import load_documents

KNOWLEDGE = Path(__file__).resolve().parents[3] / "knowledge"
REQUIRED_SECTIONS = ("## Symptoms", "## Likely causes", "## How to check", "## How to fix", "## Safety")
# Guides that are reference tables rather than step-by-step fixes
SECTION_EXEMPT = {"docker/exit-codes.md", "docker/container-restarts.md", "terraform/plan-errors.md"}
EXPECTED_CATEGORIES = {"kubernetes", "docker", "cicd", "terraform", "http"}


@pytest.fixture(scope="module")
def loaded():  # type: ignore[no-untyped-def]
    return load_documents(KNOWLEDGE)


def test_every_guide_loads_and_nothing_is_skipped(loaded) -> None:  # type: ignore[no-untyped-def]
    assert loaded.skipped == []
    assert len(loaded.documents) >= 13
    assert {d.category for d in loaded.documents} == EXPECTED_CATEGORIES


def test_every_guide_has_a_front_matter_title_and_a_safety_section(loaded) -> None:  # type: ignore[no-untyped-def]
    for document in loaded.documents:
        raw = (KNOWLEDGE / document.source).read_text(encoding="utf-8").replace("\r\n", "\n")
        assert raw.startswith("---\ntitle: "), document.source
        assert "## Safety" in raw, document.source
        assert "\n# " in raw, document.source


def test_step_by_step_guides_have_all_standard_sections() -> None:
    for path in sorted(KNOWLEDGE.rglob("*.md")):
        source = path.relative_to(KNOWLEDGE).as_posix()
        if source in SECTION_EXEMPT:
            continue
        raw = path.read_text(encoding="utf-8")
        missing = [section for section in REQUIRED_SECTIONS if section not in raw]
        assert not missing, f"{source} misses {missing}"


def test_chunks_are_small_and_every_guide_has_several(loaded) -> None:  # type: ignore[no-untyped-def]
    for document in loaded.documents:
        chunks = chunk_documents([document], 1000, 150)
        assert len(chunks) >= 3, document.source
        assert all(len(chunk.text) <= 1000 for chunk in chunks), document.source


def test_no_guide_contains_something_that_looks_like_a_secret() -> None:
    for path in KNOWLEDGE.rglob("*.md"):
        text = path.read_text(encoding="utf-8").lower()
        for marker in ("password=", "secret=", "api_key=", "begin private key", "ghp_"):
            assert marker not in text, f"{path.name} contains {marker}"