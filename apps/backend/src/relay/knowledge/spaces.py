"""Embedding-space identity.

A retrieval space is the provider, model id, vector width, and configuration
version that produced a vector. Vectors from different spaces are never
searched together. Changing a model name does not make an old vector usable.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from relay.knowledge.embeddings import EmbeddingProvider, require_dimensions
from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.models.knowledge import (
    EMBEDDING_384_DIMENSIONS,
    EMBEDDING_DIMENSIONS,
    SUPPORTED_EMBEDDING_DIMENSIONS,
    ChunkEmbeddingSpace,
    DocumentChunk,
)


@dataclass(frozen=True)
class EmbeddingSpace:
    provider: str
    model: str
    dimensions: int
    version: str


def space_of(provider: EmbeddingProvider) -> EmbeddingSpace:
    version = getattr(provider, "version", None)
    if not isinstance(version, str) or not version.strip():
        version = "1"
    return EmbeddingSpace(
        provider=str(provider.provider).strip(),
        model=str(provider.model).strip(),
        dimensions=int(provider.dimensions),
        version=version.strip(),
    )


def space_payload(space: EmbeddingSpace) -> dict[str, object]:
    return {
        "provider": space.provider,
        "model": space.model,
        "dimensions": space.dimensions,
        "version": space.version,
    }


def vector_column(dimensions: int):
    if dimensions == EMBEDDING_384_DIMENSIONS:
        return DocumentChunk.embedding_384
    if dimensions == EMBEDDING_DIMENSIONS:
        return DocumentChunk.embedding
    raise KnowledgeConfigError(
        "embedding_dimension_mismatch",
        f"No vector column is registered for {dimensions} dimensions.",
    )


def write_vector(chunk: DocumentChunk, vector: Sequence[float], space: EmbeddingSpace) -> None:
    if space.dimensions not in SUPPORTED_EMBEDDING_DIMENSIONS:
        raise KnowledgeConfigError(
            "embedding_dimension_mismatch",
            f"No vector column is registered for {space.dimensions} dimensions.",
        )
    values = require_dimensions(vector, space.dimensions)
    if space.dimensions == EMBEDDING_384_DIMENSIONS:
        chunk.embedding_384 = values
        return
    chunk.embedding = values


def merge_embedding_metadata(metadata: dict, space: EmbeddingSpace) -> dict:
    """Replace the embedding identity and keep document metadata."""

    payload = dict(metadata)
    kept: list[object] = []
    recorded = payload.get("embedding_spaces")
    if isinstance(recorded, list):
        for item in recorded:
            if isinstance(item, dict) and item.get("dimensions") != space.dimensions:
                kept.append(item)
    kept.append(space_payload(space))
    payload["embedding_spaces"] = kept
    payload["embedding_provider"] = space.provider
    payload["embedding_model"] = space.model
    payload["embedding_dimensions"] = space.dimensions
    payload["embedding_version"] = space.version
    return payload


def spaces_conflict(stored: Sequence[EmbeddingSpace], target: EmbeddingSpace) -> str | None:
    """Same width and a different identity cannot share one vector column."""

    for item in stored:
        if item.dimensions != target.dimensions or item == target:
            continue
        return (
            f"This workspace already stores {item.dimensions}-dimensional embeddings from "
            f"{item.provider}/{item.model} version {item.version}. "
            f"{target.provider}/{target.model} version {target.version} is a different embedding space. "
            "Re-embed the workspace before writing new vectors. "
            "Changing the model name does not make the stored vectors compatible."
        )
    return None


def stored_spaces(session: Session, workspace_id: UUID) -> list[EmbeddingSpace]:
    # Sessions are opened with autoflush disabled. Compatibility checks still
    # need to see space rows recorded earlier in this transaction.
    session.flush()
    rows = session.execute(
        select(
            ChunkEmbeddingSpace.provider,
            ChunkEmbeddingSpace.model,
            ChunkEmbeddingSpace.dimensions,
            ChunkEmbeddingSpace.config_version,
        )
        .where(ChunkEmbeddingSpace.workspace_id == workspace_id)
        .distinct()
    ).all()
    return [
        EmbeddingSpace(
            provider=str(row[0]),
            model=str(row[1]),
            dimensions=int(row[2]),
            version=str(row[3]),
        )
        for row in rows
    ]


def assert_can_write(session: Session, workspace_id: UUID, space: EmbeddingSpace, *, replace: bool = False) -> None:
    if space.dimensions not in SUPPORTED_EMBEDDING_DIMENSIONS:
        raise KnowledgeConfigError(
            "embedding_dimension_mismatch",
            f"No vector column is registered for {space.dimensions} dimensions.",
        )
    conflict = spaces_conflict(stored_spaces(session, workspace_id), space)
    if conflict and not replace:
        raise KnowledgeConfigError("embedding_space_incompatible", conflict)


def assert_can_retrieve(session: Session, workspace_id: UUID, space: EmbeddingSpace) -> None:
    stored = stored_spaces(session, workspace_id)
    if any(item == space for item in stored):
        return
    chunk_count = session.scalar(
        select(func.count()).select_from(DocumentChunk).where(DocumentChunk.workspace_id == workspace_id)
    )
    if not stored and not chunk_count:
        return
    raise KnowledgeError(
        "embedding_space_incompatible",
        "Stored embeddings were produced by a different provider, model, dimension, or version. "
        "Re-embed this workspace before asking questions. "
        "Changing the embedding model name does not make existing vectors compatible.",
    )


def record_space(session: Session, chunk: DocumentChunk, space: EmbeddingSpace, *, replace: bool) -> None:
    existing = session.scalar(
        select(ChunkEmbeddingSpace).where(
            ChunkEmbeddingSpace.chunk_id == chunk.id,
            ChunkEmbeddingSpace.dimensions == space.dimensions,
        )
    )
    if existing is None:
        session.add(
            ChunkEmbeddingSpace(
                chunk_id=chunk.id,
                workspace_id=chunk.workspace_id,
                dimensions=space.dimensions,
                provider=space.provider,
                model=space.model,
                config_version=space.version,
            )
        )
        return
    same = (
        existing.provider == space.provider
        and existing.model == space.model
        and existing.config_version == space.version
        and existing.workspace_id == chunk.workspace_id
    )
    if same:
        return
    if not replace:
        raise KnowledgeConfigError(
            "embedding_space_incompatible",
            "This chunk already has a different embedding identity for the same vector width.",
        )
    existing.provider = space.provider
    existing.model = space.model
    existing.config_version = space.version
    existing.workspace_id = chunk.workspace_id


def reembed_workspace(
    session: Session,
    workspace_id: UUID,
    embedder: EmbeddingProvider,
    *,
    replace: bool = False,
) -> dict[str, object]:
    """Write vectors for one space without deleting documents or chunk text.

    A different vector width is stored beside the old width. The same width
    and a different model replaces that width only when ``replace`` is set,
    because one column cannot hold two models.
    """

    space = space_of(embedder)
    assert_can_write(session, workspace_id, space, replace=replace)
    chunks = list(
        session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.workspace_id == workspace_id)
            .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
        ).all()
    )
    if not chunks:
        return {"documents": 0, "chunks": 0, "replaced": replace, "space": space_payload(space)}
    vectors = embedder.embed_documents([chunk.content for chunk in chunks])
    if len(vectors) != len(chunks):
        raise KnowledgeError("embedding_unavailable", "The embedding provider returned an incomplete response.")
    documents: set[UUID] = set()
    for chunk, vector in zip(chunks, vectors, strict=True):
        content = chunk.content
        metadata = dict(chunk.chunk_metadata or {})
        write_vector(chunk, vector, space)
        chunk.chunk_metadata = merge_embedding_metadata(metadata, space)
        if chunk.content != content:
            raise KnowledgeError("embedding_unavailable", "Re-embedding changed chunk text.")
        documents.add(chunk.document_id)
    session.flush()
    for chunk in chunks:
        record_space(session, chunk, space, replace=replace)
    session.flush()
    return {
        "documents": len(documents),
        "chunks": len(chunks),
        "replaced": replace,
        "space": space_payload(space),
    }
