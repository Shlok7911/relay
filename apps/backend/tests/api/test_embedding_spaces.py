"""Embedding spaces stay separate, and re-embedding keeps document text."""

import hashlib
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import undefer

from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.knowledge.retrieve import search_chunks
from relay.knowledge.spaces import EmbeddingSpace, assert_can_retrieve, reembed_workspace
from relay.models.knowledge import EMBEDDING_DIMENSIONS, ChunkEmbeddingSpace, Document, DocumentChunk
from relay.models.tables import Workspace


class FixedEmbedder:
    def __init__(self, model: str, *, dimensions: int, fill: float, version: str = "1") -> None:
        self.provider = "local"
        self.model = model
        self.dimensions = dimensions
        self.version = version
        self.fill = fill

    def embed_documents(self, texts):
        return [[self.fill] * self.dimensions for _ in texts]

    def embed_query(self, text: str):
        return self.embed_documents([text])[0]


def _workspace(session, name: str) -> Workspace:
    workspace = Workspace(name=name, slug=f"{name}-{uuid4().hex[:8]}")
    session.add(workspace)
    session.flush()
    return workspace


def _document(session, workspace: Workspace, filename: str = "hr-policy.txt") -> Document:
    document = Document(
        workspace_id=workspace.id,
        filename=filename,
        content_type="text/plain",
        file_size=32,
        checksum=hashlib.sha256(filename.encode()).hexdigest(),
        status="ready",
    )
    session.add(document)
    session.flush()
    return document


def _vector(width: int, fill: float) -> list[float]:
    return [fill] * width


def _legacy_chunk(session, document: Document, content: str, *, chunk_index: int, fill: float) -> DocumentChunk:
    chunk = DocumentChunk(
        workspace_id=document.workspace_id,
        document_id=document.id,
        chunk_index=chunk_index,
        content=content,
        chunk_metadata={
            "filename": document.filename,
            "page": 2,
            "section": "Expenses",
            "version": "2024.1",
            "effective_date": "2024-01-01",
        },
        embedding=_vector(EMBEDDING_DIMENSIONS, fill),
    )
    session.add(chunk)
    session.flush()
    session.add(
        ChunkEmbeddingSpace(
            chunk_id=chunk.id,
            workspace_id=document.workspace_id,
            dimensions=EMBEDDING_DIMENSIONS,
            provider="openrouter",
            model="openai/text-embedding-3-small",
            config_version="legacy",
        )
    )
    session.flush()
    return chunk


def _reload(session, chunk_id):
    session.expire_all()
    return session.scalar(
        select(DocumentChunk)
        .options(undefer(DocumentChunk.embedding), undefer(DocumentChunk.embedding_384))
        .where(DocumentChunk.id == chunk_id)
    )


def test_reembedding_keeps_text_and_does_not_mix_spaces(session):
    workspace = _workspace(session, "Acme")
    document = _document(session, workspace)
    original = _vector(EMBEDDING_DIMENSIONS, 0.25)
    chunk = _legacy_chunk(session, document, "Expense reports are due within 30 days.", chunk_index=0, fill=0.25)
    other = _legacy_chunk(session, document, "The office is closed on Sundays.", chunk_index=1, fill=0.5)
    embedder = FixedEmbedder("BAAI/bge-small-en-v1.5", dimensions=384, fill=0.5)

    result = reembed_workspace(session, workspace.id, embedder)
    loaded = _reload(session, chunk.id)

    assert result["chunks"] == 2
    assert result["documents"] == 1
    assert loaded.content == "Expense reports are due within 30 days."
    assert len(loaded.embedding) == EMBEDDING_DIMENSIONS
    assert loaded.embedding[0] == pytest.approx(original[0])
    assert loaded.embedding_384 == pytest.approx(_vector(384, 0.5))
    assert loaded.chunk_metadata["filename"] == "hr-policy.txt"
    assert loaded.chunk_metadata["page"] == 2
    assert loaded.chunk_metadata["section"] == "Expenses"
    assert loaded.chunk_metadata["version"] == "2024.1"
    assert loaded.chunk_metadata["effective_date"] == "2024-01-01"
    assert session.get(Document, document.id).filename == "hr-policy.txt"
    assert session.scalar(select(func.count()).select_from(Document).where(Document.workspace_id == workspace.id)) == 1

    rival = FixedEmbedder("BAAI/bge-base-en-v1.5", dimensions=384, fill=0.75)
    with pytest.raises(KnowledgeConfigError) as conflict:
        reembed_workspace(session, workspace.id, rival)
    assert conflict.value.code == "embedding_space_incompatible"
    assert _reload(session, chunk.id).embedding_384 == pytest.approx(_vector(384, 0.5))
    assert _reload(session, chunk.id).content == "Expense reports are due within 30 days."

    replaced = reembed_workspace(session, workspace.id, rival, replace=True)
    rewritten = _reload(session, chunk.id)
    assert replaced["chunks"] == 2
    assert rewritten.content == "Expense reports are due within 30 days."
    assert rewritten.embedding[0] == pytest.approx(0.25)
    assert rewritten.embedding_384 == pytest.approx(_vector(384, 0.75))

    local_space = EmbeddingSpace("local", "BAAI/bge-base-en-v1.5", 384, "1")
    legacy_space = EmbeddingSpace("openrouter", "openai/text-embedding-3-small", EMBEDDING_DIMENSIONS, "legacy")
    local_hits = search_chunks(session, workspace.id, _vector(384, 0.75), limit=5, space=local_space)
    legacy_hits = search_chunks(session, workspace.id, original, limit=5, space=legacy_space)
    assert {hit.chunk_id for hit in local_hits} == {chunk.id, other.id}
    assert {hit.chunk_id for hit in legacy_hits} == {chunk.id, other.id}

    legacy_only = _workspace(session, "Legacy")
    legacy_document = _document(session, legacy_only, "old.txt")
    _legacy_chunk(session, legacy_document, "Old policy text.", chunk_index=0, fill=0.25)
    with pytest.raises(KnowledgeError) as blocked:
        assert_can_retrieve(session, legacy_only.id, local_space)
    assert blocked.value.code == "embedding_space_incompatible"
    assert search_chunks(session, legacy_only.id, _vector(384, 0.75), limit=5, space=local_space) == []

    local_only = _workspace(session, "Local")
    local_document = _document(session, local_only, "new.txt")
    local_chunk = DocumentChunk(
        workspace_id=local_only.id,
        document_id=local_document.id,
        chunk_index=0,
        content="Local policy text.",
        chunk_metadata={"filename": "new.txt"},
        embedding_384=_vector(384, 0.75),
    )
    session.add(local_chunk)
    session.flush()
    session.add(
        ChunkEmbeddingSpace(
            chunk_id=local_chunk.id,
            workspace_id=local_only.id,
            dimensions=384,
            provider="local",
            model="BAAI/bge-base-en-v1.5",
            config_version="1",
        )
    )
    session.flush()

    owner_ids = {hit.chunk_id for hit in search_chunks(session, workspace.id, _vector(384, 0.75), limit=5, space=local_space)}
    local_ids = {hit.chunk_id for hit in search_chunks(session, local_only.id, _vector(384, 0.75), limit=5, space=local_space)}
    unscoped = search_chunks(session, local_only.id, original, limit=5)
    assert local_chunk.id not in owner_ids
    assert local_ids == {local_chunk.id}
    assert unscoped == []
    assert_can_retrieve(session, _workspace(session, "Empty").id, local_space)
