"""Unit tests for the knowledge loader and the chunker (temporary folders, no model)."""

import os
from pathlib import Path

import pytest

from app.rag.chunker import chunk_document, chunk_documents
from app.rag.documents import Chunk, Document
from app.rag.loader import MAX_FILE_BYTES, load_documents, make_doc_id, parse_document

GUIDE = """# Pod restarts

Short intro about restarting pods and why it matters for the application.

## CrashLoopBackOff

The container starts, fails and Kubernetes waits longer before every new start.

```bash
kubectl logs my-pod --previous
# Not a heading
```

## OOMKilled

The container used more memory than its limit and the kernel killed it (exit code 137).
"""


def doc(text: str, source: str = "troubleshooting/pods.md") -> Document:
    return parse_document(source, text)


# ---------------- loader ----------------

def write(root: Path, name: str, content: str | bytes) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8", newline="")


def test_parse_document_finds_title_category_and_stable_id() -> None:
    d = doc(GUIDE)
    assert d.title == "Pod restarts"
    assert d.category == "troubleshooting"
    assert d.source == "troubleshooting/pods.md"
    assert d.doc_id == make_doc_id("troubleshooting/pods.md") == doc("other text", "troubleshooting/pods.md").doc_id
    assert d.doc_id != make_doc_id("troubleshooting/other.md")


def test_front_matter_title_wins_and_front_matter_is_removed() -> None:
    d = doc('---\ntitle: "Debug Pods"\nweight: 3\n---\n# Heading\nbody text here', "kubernetes/debug.md")
    assert d.title == "Debug Pods"
    assert d.text.startswith("# Heading")
    assert "weight" not in d.text


def test_title_falls_back_to_the_file_name_and_top_level_files_are_general() -> None:
    d = doc("only text without a heading", "oom-killed_notes.txt")
    assert d.title == "oom killed notes"
    assert d.category == "general"


def test_line_endings_and_bom_are_normalized() -> None:
    d = doc("\ufeff# T\r\nline one\r\nline two\r\n")
    assert "\r" not in d.text and not d.text.startswith("\ufeff")


def test_load_documents_reads_sorted_and_reports_skips(tmp_path: Path) -> None:
    write(tmp_path, "kubernetes/b.md", "# B\ntext of b")
    write(tmp_path, "docker/a.md", "# A\ntext of a")
    write(tmp_path, "notes.txt", "plain notes")
    write(tmp_path, "image.png", b"\x89PNG")
    write(tmp_path, ".hidden/secret.md", "# hidden")
    write(tmp_path, ".dotfile.md", "# hidden file")
    write(tmp_path, "bad.md", b"\xff\xfe\x00bad")
    write(tmp_path, "empty.md", "   \n")
    write(tmp_path, "big.md", "x" * (MAX_FILE_BYTES + 1))

    result = load_documents(tmp_path)

    assert [d.source for d in result.documents] == ["docker/a.md", "kubernetes/b.md", "notes.txt"]
    assert {s.source: s.reason for s in result.skipped} == {
        "bad.md": "not valid UTF-8",
        "empty.md": "empty",
        "big.md": "file is too big",
    }


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="symlinks not supported")
def test_symbolic_links_are_never_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    write(outside, "secret.md", "# Secret\nnot knowledge")
    root = tmp_path / "knowledge"
    root.mkdir()
    write(root, "ok.md", "# Ok\nfine")
    try:
        os.symlink(outside, root / "linked-dir", target_is_directory=True)
        os.symlink(outside / "secret.md", root / "linked-file.md")
    except OSError:
        pytest.skip("cannot create symlinks here (Windows needs developer mode or admin rights)")
    result = load_documents(root)
    assert [d.source for d in result.documents] == ["ok.md"]
    assert [s.reason for s in result.skipped] == ["not a regular file"]


def test_missing_folder_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        load_documents(tmp_path / "nope")


# ---------------- chunker ----------------

def test_chunks_follow_the_headings_and_know_their_path() -> None:
    chunks = chunk_document(doc(GUIDE))
    assert [c.heading for c in chunks] == ["Pod restarts", "Pod restarts > CrashLoopBackOff", "Pod restarts > OOMKilled"]
    assert [c.index for c in chunks] == [0, 1, 2]
    assert chunks[0].chunk_id == f"{chunks[0].doc_id}:0000"
    assert all(c.source == "troubleshooting/pods.md" and c.category == "troubleshooting" for c in chunks)
    assert "exit code 137" in chunks[2].text


def test_code_blocks_stay_together_and_hash_lines_in_code_are_not_headings() -> None:
    chunks = chunk_document(doc(GUIDE))
    crash = chunks[1]
    assert "kubectl logs my-pod --previous\n# Not a heading\n```" in crash.text
    assert not any(c.heading.endswith("Not a heading") for c in chunks)


def test_long_sections_are_split_with_overlap_and_respect_max_chars() -> None:
    paragraphs = [f"Paragraph number {i} " + " ".join(["word"] * 30) for i in range(12)]
    text = "# Long\n\n" + "\n\n".join(paragraphs)
    chunks = chunk_document(doc(text), max_chars=500, overlap_chars=200)
    assert len(chunks) > 3
    assert all(len(c.text) <= 500 for c in chunks)
    assert all(c.heading == "Long" for c in chunks)
    for before, after in zip(chunks, chunks[1:]):
        last_paragraph = before.text.split("\n\n")[-1]
        assert after.text.startswith(last_paragraph)
    joined = "\n".join(c.text for c in chunks)
    assert all(p in joined for p in paragraphs)


def test_no_overlap_when_disabled() -> None:
    paragraphs = [f"Paragraph {i} " + " ".join(["word"] * 30) for i in range(8)]
    chunks = chunk_document(doc("# T\n\n" + "\n\n".join(paragraphs)), max_chars=400, overlap_chars=0)
    seen = [p for c in chunks for p in c.text.split("\n\n")]
    assert sorted(seen) == sorted(paragraphs)


def test_a_huge_line_is_cut_by_characters() -> None:
    chunks = chunk_document(doc("# T\n\n" + "A" * 1500), max_chars=400, overlap_chars=50)
    assert len(chunks) >= 4
    assert all(len(c.text) <= 400 for c in chunks)
    assert sum(len(c.text) for c in chunks) >= 1500


def test_a_huge_code_block_is_cut_by_lines() -> None:
    code = "```\n" + "\n".join(f"line {i} of the log output" for i in range(100)) + "\n```"
    chunks = chunk_document(doc("# T\n\n" + code), max_chars=300, overlap_chars=0)
    assert len(chunks) > 5
    assert all(len(c.text) <= 300 for c in chunks)


def test_tiny_and_empty_sections_are_skipped() -> None:
    chunks = chunk_document(doc("# Title\n\n## Empty\n\n## Tiny\n\nok\n\n## Real\n\nThis section has enough real text."))
    assert [c.heading for c in chunks] == ["Title > Real"]


def test_text_without_headings_is_one_chunk_with_no_heading() -> None:
    chunks = chunk_document(doc("Just a plain note about restarting the container.", "notes.txt"))
    assert len(chunks) == 1 and chunks[0].heading == ""


def test_chunk_ids_are_stable_and_unique_across_documents() -> None:
    docs = [doc(GUIDE, "a/one.md"), doc(GUIDE, "b/two.md")]
    first = chunk_documents(docs)
    second = chunk_documents(docs)
    assert [c.chunk_id for c in first] == [c.chunk_id for c in second]
    assert len({c.chunk_id for c in first}) == len(first) == 6


@pytest.mark.parametrize(
    "kwargs", [{"max_chars": 100}, {"max_chars": 5000}, {"max_chars": 400, "overlap_chars": 201}, {"overlap_chars": -1}]
)
def test_invalid_settings_are_rejected(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        chunk_document(doc(GUIDE), **kwargs)
    with pytest.raises(ValueError):
        chunk_documents([], **kwargs)


def test_embedding_text_puts_title_and_section_in_front() -> None:
    chunk = Chunk(
        chunk_id="x:0000", doc_id="x", source="s.md", title="Pod restarts", category="c",
        heading="Pod restarts > OOMKilled", index=0, text="body",
    )
    assert chunk.embedding_text() == "Pod restarts > OOMKilled\n\nbody"
    other = chunk.model_copy(update={"heading": "Other part"})
    assert other.embedding_text() == "Pod restarts > Other part\n\nbody"
    plain = chunk.model_copy(update={"heading": ""})
    assert plain.embedding_text() == "Pod restarts\n\nbody"


# ---------------- preview command ----------------

def test_chunk_preview_reports_counts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from app.rag.chunk_preview import main

    write(tmp_path, "kubernetes/pods.md", GUIDE)
    write(tmp_path, "broken.md", b"\xff\xfe\x00")
    assert main([str(tmp_path), "--show", "1"]) == 0
    out = capsys.readouterr().out
    assert "documents: 1   skipped: 1   chunks: 3" in out
    assert "skipped broken.md: not valid UTF-8" in out
    assert "kubernetes/pods.md | Pod restarts" in out


def test_chunk_preview_errors_are_printed_not_raised(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from app.rag.chunk_preview import main

    assert main([str(tmp_path / "nope")]) == 1
    assert main([str(tmp_path), "--max-chars", "50"]) == 1
    assert capsys.readouterr().out.count("error:") == 2