"""Cosine search over chunks that belong to one workspace."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import cast, literal, select
from sqlalchemy.orm import Session

from relay.knowledge.fields import page_number, section_name
from relay.models.enums import DocumentStatus
from relay.models.knowledge import EMBEDDING_DIMENSIONS, Document, DocumentChunk


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    chunk_index: int
    content: str
    filename: str
    page: int | None
    section: str | None
    similarity: float
    marker: int


def search_chunks(
    session: Session,
    workspace_id: UUID,
    vector: Sequence[float],
    *,
    limit: int,
) -> list[RetrievedChunk]:
    statement = retrieval_statement(workspace_id, vector, limit=limit)
    rows = session.execute(statement).all()
    found: list[RetrievedChunk] = []
    for row in rows:
        metadata = row.chunk_metadata if isinstance(row.chunk_metadata, dict) else {}
        score = 1.0 - float(row.distance)
        found.append(
            RetrievedChunk(
                chunk_id=row.id,
                document_id=row.document_id,
                chunk_index=row.chunk_index,
                content=row.content,
                filename=row.filename,
                page=page_number(metadata),
                section=section_name(metadata),
                similarity=score,
                marker=0,
            )
        )
    return found


def retrieval_statement(workspace_id: UUID, vector: Sequence[float], *, limit: int):
    distance = DocumentChunk.embedding.cosine_distance(_query_vector(vector))
    return (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            DocumentChunk.chunk_index,
            DocumentChunk.content,
            DocumentChunk.chunk_metadata,
            Document.filename,
            distance.label("distance"),
        )
        .join(
            Document,
            (Document.id == DocumentChunk.document_id)
            & (Document.workspace_id == DocumentChunk.workspace_id),
        )
        .where(
            DocumentChunk.workspace_id == workspace_id,
            Document.status == DocumentStatus.READY.value,
        )
        .order_by(distance)
        .limit(limit)
    )


def _query_vector(vector: Sequence[float]):
    text = "[" + ",".join(str(float(item)) for item in vector) + "]"
    return cast(literal(text), Vector(EMBEDDING_DIMENSIONS))
