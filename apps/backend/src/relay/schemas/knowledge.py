"""HTTP models for the knowledge library and the assistant.

Workspace ids stay off these responses. The browser is not a source of
workspace authority.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DocumentView(BaseModel):
    id: UUID
    filename: str
    content_type: str
    file_size: int
    status: str
    error_detail: str | None
    chunk_count: int
    created_at: datetime
    updated_at: datetime


class DocumentListView(BaseModel):
    documents: list[DocumentView]


class ChunkView(BaseModel):
    id: UUID
    chunk_index: int
    content: str
    page: int | None
    section: str | None


class ChunkListView(BaseModel):
    document_id: UUID
    chunks: list[ChunkView]


class QuestionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=4000)

    @field_validator("question")
    @classmethod
    def _trimmed(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question is required")
        return cleaned


class CitationView(BaseModel):
    marker: int
    document_id: UUID
    chunk_id: UUID
    filename: str
    page: int | None
    section: str | None
    chunk_index: int
    excerpt: str
    similarity: float
    version: str | None = None
    effective_date: str | None = None


class ConflictView(BaseModel):
    summary: str
    markers: list[int]


class RetrievalHitView(BaseModel):
    rank: int
    chunk_id: UUID
    document_id: UUID
    filename: str
    page: int | None
    section: str | None
    similarity: float
    lexical_score: float
    kept: bool
    excerpt: str
    method: str | None = None
    rank_before: int | None = None
    rank_after: int | None = None


class AnswerView(BaseModel):
    answer: str
    insufficient_evidence: bool
    citations: list[CitationView]
    inferences: list[str]
    sources_retrieved: int = 0
    conflicts: list[ConflictView] = []
    retrieval: list[RetrievalHitView] | None = None
    retrieval_ms: float | None = None
    retrieval_method: str | None = None
    reranked: bool | None = None
