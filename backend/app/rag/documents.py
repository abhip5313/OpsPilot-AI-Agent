"""Data models of the knowledge base: documents and the chunks they are cut into."""

from pydantic import BaseModel, Field

MAX_HEADING_CHARS = 300


class Document(BaseModel):
    """One knowledge file. doc_id is stable: the same file path always gives the same id."""

    doc_id: str
    source: str  # path relative to the knowledge folder, with forward slashes
    title: str
    category: str  # first folder under the knowledge folder (kubernetes, docker, ...) or "general"
    text: str


class Chunk(BaseModel):
    """A piece of a document that is small enough to embed and to show as evidence."""

    chunk_id: str  # <doc_id>:<index>, stable for the same file and the same chunk settings
    doc_id: str
    source: str
    title: str
    category: str
    heading: str = Field(default="", max_length=MAX_HEADING_CHARS)  # "Section > Subsection"
    index: int
    text: str

    def embedding_text(self) -> str:
        """The text that is embedded: the chunk with its title and section path in front of it."""
        if not self.heading:
            head = self.title
        elif self.heading.startswith(self.title):
            head = self.heading
        else:
            head = f"{self.title} > {self.heading}"
        return f"{head}\n\n{self.text}"


class SkippedFile(BaseModel):
    """A file the loader did not read, and why."""

    source: str
    reason: str


class LoadResult(BaseModel):
    documents: list[Document]
    skipped: list[SkippedFile] = Field(default_factory=list)