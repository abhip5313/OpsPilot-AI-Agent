"""Cut documents into chunks for embedding.

Markdown is cut along its headings first, so a chunk belongs to one section and knows its
section path ("Pod restarts > OOMKilled"). Fenced code blocks are never cut in the middle
unless they are bigger than a whole chunk. Inside a section, paragraphs are packed up to
max_chars and the last paragraph of a chunk is repeated at the start of the next one
(overlap), so an answer that sits on a border is still found.
"""

import re

from app.rag.documents import MAX_HEADING_CHARS, Chunk, Document

MIN_CHUNK_CHARS = 20
DEFAULT_MAX_CHARS = 1000
DEFAULT_OVERLAP_CHARS = 150

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def _sections(text: str) -> list[tuple[str, list[str]]]:
    """Split markdown into (heading path, body lines). Headings inside code fences are ignored."""
    sections: list[tuple[str, list[str]]] = []
    stack: list[tuple[int, str]] = []
    body: list[str] = []
    path = ""
    in_fence = False
    for line in text.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
        heading = None if in_fence else _HEADING.match(line)
        if heading:
            sections.append((path, body))
            body = []
            level, title = len(heading.group(1)), heading.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            path = " > ".join(item[1] for item in stack)[:MAX_HEADING_CHARS]
        else:
            body.append(line)
    sections.append((path, body))
    return sections


def _blocks(lines: list[str]) -> list[str]:
    """Group lines into blocks: paragraphs, and whole fenced code blocks."""
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False

    def flush() -> None:
        if current:
            block = "\n".join(current).strip("\n")
            if block.strip():
                blocks.append(block)
            current.clear()

    for line in lines:
        if _FENCE.match(line):
            if not in_fence:
                flush()
            in_fence = not in_fence
            current.append(line)
            if not in_fence:
                flush()
        elif in_fence:
            current.append(line)
        elif not line.strip():
            flush()
        else:
            current.append(line)
    flush()
    return blocks


def _split_long(block: str, max_chars: int, overlap: int) -> list[str]:
    """Cut a block that is longer than max_chars: by lines first, by characters if a line is too long."""
    pieces: list[str] = []
    current = ""
    for line in block.split("\n"):
        while len(line) > max_chars:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(line[:max_chars])
            line = line[max_chars - overlap:] if overlap else line[max_chars:]
        if current and len(current) + 1 + len(line) > max_chars:
            pieces.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        pieces.append(current)
    return pieces


def _pack(blocks: list[str], max_chars: int, overlap: int) -> list[str]:
    """Pack blocks into texts of at most max_chars, repeating a short last block as overlap."""
    units: list[str] = []
    for block in blocks:
        units.extend(_split_long(block, max_chars, overlap) if len(block) > max_chars else [block])

    texts: list[str] = []
    current: list[str] = []
    size = 0
    for unit in units:
        extra = len(unit) + (2 if current else 0)
        if current and size + extra > max_chars:
            texts.append("\n\n".join(current))
            tail = current[-1]
            current = [tail] if overlap and len(tail) <= overlap and len(tail) + 2 + len(unit) <= max_chars else []
            size = len(tail) if current else 0
            extra = len(unit) + (2 if current else 0)
        current.append(unit)
        size += extra
    if current:
        texts.append("\n\n".join(current))
    return texts


def _check_settings(max_chars: int, overlap_chars: int) -> None:
    if not 200 <= max_chars <= 4000:
        raise ValueError("max_chars must be between 200 and 4000")
    if not 0 <= overlap_chars <= max_chars // 2:
        raise ValueError("overlap_chars must be between 0 and max_chars / 2")


def chunk_document(
    document: Document, max_chars: int = DEFAULT_MAX_CHARS, overlap_chars: int = DEFAULT_OVERLAP_CHARS
) -> list[Chunk]:
    """Cut one document into chunks (in reading order).

    Raises:
        ValueError: max_chars is not 200 to 4000, or overlap_chars is not 0 to max_chars / 2.
    """
    _check_settings(max_chars, overlap_chars)

    chunks: list[Chunk] = []
    for heading, lines in _sections(document.text):
        for text in _pack(_blocks(lines), max_chars, overlap_chars):
            if len(text.strip()) < MIN_CHUNK_CHARS:
                continue
            index = len(chunks)
            chunks.append(
                Chunk(
                    chunk_id=f"{document.doc_id}:{index:04d}",
                    doc_id=document.doc_id,
                    source=document.source,
                    title=document.title,
                    category=document.category,
                    heading=heading,
                    index=index,
                    text=text,
                )
            )
    return chunks


def chunk_documents(
    documents: list[Document], max_chars: int = DEFAULT_MAX_CHARS, overlap_chars: int = DEFAULT_OVERLAP_CHARS
) -> list[Chunk]:
    """Chunk several documents (the settings are checked even when there are no documents)."""
    _check_settings(max_chars, overlap_chars)
    chunks: list[Chunk] = []
    for document in documents:
        chunks.extend(chunk_document(document, max_chars, overlap_chars))
    return chunks