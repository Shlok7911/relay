"""Workspace documents and the chunks used for retrieval.

Spreadsheet ingestion tables stay untouched. A chunk's workspace must match
its document, and the embedding column is the pgvector type created by the
knowledge migration.
"""

import uuid
from datetime import datetime
from enum import Enum

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    cast,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from relay.models.base import Base
from relay.models.enums import DocumentStatus

EMBEDDING_DIMENSIONS = 1536
EMBEDDING_384_DIMENSIONS = 384
# Widths that have a real vector column. A new width needs a migration.
SUPPORTED_EMBEDDING_DIMENSIONS = frozenset({EMBEDDING_DIMENSIONS, EMBEDDING_384_DIMENSIONS})


class CastingVector(Vector):
    """Bind embeddings as text and cast them to ``vector`` in SQL.

    psycopg otherwise sends the parameter as text, which Postgres will not
    assign to a vector column.
    """

    cache_ok = True

    def bind_expression(self, bindvalue):
        return cast(bindvalue, Vector(self.dim))


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _in(column: str, enum_cls: type[Enum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum_cls)
    return f"{column} IN ({values})"


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(_in("status", DocumentStatus), name="status"),
        CheckConstraint("file_size >= 0", name="file_size_nonnegative"),
        CheckConstraint("checksum ~ '^[0-9a-f]{64}$'", name="checksum_sha256"),
        CheckConstraint("length(btrim(filename)) > 0", name="filename_present"),
        CheckConstraint("length(btrim(content_type)) > 0", name="content_type_present"),
        UniqueConstraint("id", "workspace_id", name="uq_documents_id_workspace"),
        ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_documents_workspace_id_workspaces",
            ondelete="RESTRICT",
        ),
        Index("ix_documents_workspace_id", "workspace_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(128))
    file_size: Mapped[int] = mapped_column(BigInteger)
    checksum: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    error_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        CheckConstraint("chunk_index >= 0", name="chunk_index_nonnegative"),
        CheckConstraint("length(btrim(content)) > 0", name="content_present"),
        UniqueConstraint("document_id", "chunk_index", name="uq_document_chunks_document_chunk"),
        ForeignKeyConstraint(
            ["document_id", "workspace_id"],
            ["documents.id", "documents.workspace_id"],
            name="fk_document_chunks_document_workspace_documents",
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_document_chunks_id_workspace"),
        CheckConstraint(
            "embedding IS NOT NULL OR embedding_384 IS NOT NULL",
            name="embedding_present",
        ),
        Index("ix_document_chunks_workspace_id", "workspace_id"),
        Index(
            "ix_document_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index(
            "ix_document_chunks_embedding_384_hnsw",
            "embedding_384",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding_384": "vector_cosine_ops"},
            postgresql_where=text("embedding_384 IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    chunk_metadata: Mapped[dict] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=func.jsonb_build_object(),
    )
    # Legacy 1536-dimensional space. Null only when the chunk lives in another width.
    embedding: Mapped[list[float] | None] = mapped_column(
        CastingVector(EMBEDDING_DIMENSIONS),
        nullable=True,
        deferred=True,
    )
    embedding_384: Mapped[list[float] | None] = mapped_column(
        CastingVector(EMBEDDING_384_DIMENSIONS),
        nullable=True,
        deferred=True,
    )
    created_at: Mapped[datetime] = _created_at()


class ChunkEmbeddingSpace(Base):
    """One embedding identity per chunk and vector width.

    A chunk may keep a 1536-dimensional vector and a 384-dimensional vector
    at the same time. It may not record two models for the same width,
    because that width has only one column.
    """

    __tablename__ = "chunk_embedding_spaces"
    __table_args__ = (
        CheckConstraint("dimensions IN (384, 1536)", name="dimensions_supported"),
        CheckConstraint("length(btrim(provider)) > 0", name="provider_present"),
        CheckConstraint("length(btrim(model)) > 0", name="model_present"),
        CheckConstraint("length(btrim(config_version)) > 0", name="version_present"),
        ForeignKeyConstraint(
            ["chunk_id", "workspace_id"],
            ["document_chunks.id", "document_chunks.workspace_id"],
            name="fk_chunk_embedding_spaces_chunk_workspace",
            ondelete="CASCADE",
        ),
        Index(
            "ix_chunk_embedding_spaces_workspace_identity",
            "workspace_id",
            "provider",
            "model",
            "dimensions",
            "config_version",
        ),
    )

    chunk_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    dimensions: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(256))
    config_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()
