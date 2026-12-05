"""Load knowledge files (markdown or text) from one folder.

Safety: only regular files inside the folder are read. Symbolic links are never followed,
hidden files and folders are skipped, big files are skipped, and a file that is not
valid UTF-8 is skipped (and reported) instead of stopping the whole load.
"""

import hashlib
import os
import re
from pathlib import Path

from app.rag.documents import Document, LoadResult, SkippedFile

ALLOWED_EXTENSIONS = frozenset({".md", ".markdown", ".txt"})
MAX_FILE_BYTES = 1_000_000
MAX_FILES = 5000
MAX_TITLE_CHARS = 200

_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_FM_TITLE = re.compile(r"^title:\s*(.+?)\s*$", re.MULTILINE)
_H1 = re.compile(r"^#\s+(.+?)\s*#*\s*$", re.MULTILINE)


def make_doc_id(source: str) -> str:
    """Stable id of a file: a hash of its relative path."""
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _clean_title(value: str) -> str:
    return value.strip().strip("\"'").strip()[:MAX_TITLE_CHARS]


def parse_document(source: str, raw: str) -> Document:
    """Turn the text of one file into a Document (front matter removed, title found)."""
    text = raw.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    title = ""
    match = _FRONT_MATTER.match(text)
    if match:
        found = _FM_TITLE.search(match.group(1))
        if found:
            title = _clean_title(found.group(1))
        text = text[match.end():]
    text = text.strip()
    if not title:
        heading = _H1.search(text)
        title = _clean_title(heading.group(1)) if heading else ""
    if not title:
        title = Path(source).stem.replace("-", " ").replace("_", " ")[:MAX_TITLE_CHARS]
    parts = source.split("/")
    category = parts[0] if len(parts) > 1 else "general"
    return Document(doc_id=make_doc_id(source), source=source, title=title, category=category, text=text)


def load_documents(root: Path) -> LoadResult:
    """Read every allowed file under root, sorted by path.

    Raises:
        NotADirectoryError: root is not a folder.
    """
    base = root.resolve()
    if not base.is_dir():
        raise NotADirectoryError(f"knowledge folder not found: {root}")

    documents: list[Document] = []
    skipped: list[SkippedFile] = []
    seen = 0
    for folder, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and not os.path.islink(os.path.join(folder, d))
        )
        for name in sorted(filenames):
            path = Path(folder) / name
            source = path.relative_to(base).as_posix()
            if name.startswith(".") or path.suffix.lower() not in ALLOWED_EXTENSIONS:
                continue
            seen += 1
            if seen > MAX_FILES:
                skipped.append(SkippedFile(source=source, reason="too many files"))
                continue
            if path.is_symlink() or not path.is_file():
                skipped.append(SkippedFile(source=source, reason="not a regular file"))
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                skipped.append(SkippedFile(source=source, reason="file is too big"))
                continue
            try:
                raw = path.read_bytes().decode("utf-8")
            except UnicodeDecodeError:
                skipped.append(SkippedFile(source=source, reason="not valid UTF-8"))
                continue
            except OSError:
                skipped.append(SkippedFile(source=source, reason="cannot be read"))
                continue
            document = parse_document(source, raw)
            if not document.text:
                skipped.append(SkippedFile(source=source, reason="empty"))
                continue
            documents.append(document)
    documents.sort(key=lambda d: d.source)
    return LoadResult(documents=documents, skipped=skipped)