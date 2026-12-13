"""Store a document, its chunks, and their embeddings for one workspace."""

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from relay.core.config import Settings, get_settings
from relay.core.logging import get_logger
from relay.ingestion.storage import configured_temp_root
from relay.knowledge.chunk import chunk_blocks
from relay.knowledge.embeddings import EmbeddingProvider, build_embedding_provider
from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.knowledge.spaces import assert_can_write, record_space, space_of, write_vector
from relay.knowledge.extract import extract_blocks
from relay.knowledge.fields import labels_from_text
from relay.knowledge.files import (
    content_type_for,
    remove_document_files,
    store_document_bytes,
    validate_document,
)
from relay.models.enums import DocumentStatus
from relay.models.knowledge import Document, DocumentChunk

logger = get_logger(__name__)


def ingest_document(
    session: Session,
    workspace_id: UUID,
    filename: str,
    data: bytes,
    *,
    embedder: EmbeddingProvider | None = None,
    settings: Settings | None = None,
    temp_root: Path | None = None,
) -> Document:
    active = settings if settings is not None else get_settings()
    suffix = validate_document(filename, data, max_bytes=active.upload_max_bytes)
    _ensure_chunk_settings(active)
    provider = embedder if embedder is not None else build_embedding_provider(active)
    space = space_of(provider)
    assert_can_write(session, workspace_id, space)
    root = temp_root if temp_root is not None else configured_temp_root()
    document = Document(
        workspace_id=workspace_id,
        filename=Path(filename).name,
        content_type=content_type_for(suffix),
        file_size=len(data),
        checksum=hashlib.sha256(data).hexdigest(),
        status=DocumentStatus.PROCESSING.value,
        error_detail=None,
    )
    session.add(document)
    session.flush()
    try:
        store_document_bytes(root, workspace_id, document.id, suffix, data)
        blocks = extract_blocks(suffix, data)
        version, effective = labels_from_text("\n".join(block.text for block in blocks))
        drafts = chunk_blocks(
            blocks,
            chunk_size=active.rag_chunk_size,
            overlap=active.rag_chunk_overlap,
        )
        if not drafts:
            raise KnowledgeError("no_text", "No text could be extracted from this document.")
        vectors = provider.embed_documents([draft.content for draft in drafts])
        if len(vectors) != len(drafts):
            raise KnowledgeError("embedding_unavailable", "The embedding provider returned an incomplete response.")
        stored: list[DocumentChunk] = []
        for draft, vector in zip(drafts, vectors, strict=True):
            chunk = DocumentChunk(
                workspace_id=workspace_id,
                document_id=document.id,
                chunk_index=draft.index,
                content=draft.content,
                chunk_metadata=_metadata(
                    document.filename,
                    draft.page,
                    draft.section,
                    provider,
                    version,
                    effective,
                ),
            )
            write_vector(chunk, vector, space)
            session.add(chunk)
            stored.append(chunk)
        session.flush()
        for chunk in stored:
            record_space(session, chunk, space, replace=False)
        document.status = DocumentStatus.READY.value
        document.error_detail = None
        document.updated_at = datetime.now(timezone.utc)
        session.flush()
    except KnowledgeConfigError:
        remove_document_files(root, workspace_id, document.id)
        raise
    except KnowledgeError as exc:
        _mark_failed(session, document, exc.message)
    except ValueError as exc:
        logger.warning("document chunking failed id=%s", document.id)
        if "Chunk size" in str(exc):
            remove_document_files(root, workspace_id, document.id)
            raise KnowledgeConfigError(
                "chunking_not_configured",
                "RAG_CHUNK_OVERLAP must be smaller than RAG_CHUNK_SIZE.",
            ) from exc
        _mark_failed(session, document, "The document could not be split into chunks.")
    except Exception as exc:
        logger.warning("document processing failed id=%s error=%s", document.id, type(exc).__name__)
        _mark_failed(session, document, "The document could not be processed.")
    return document


def list_documents(session: Session, workspace_id: UUID) -> list[tuple[Document, int]]:
    counts = dict(
        session.execute(
            select(DocumentChunk.document_id, func.count())
            .where(DocumentChunk.workspace_id == workspace_id)
            .group_by(DocumentChunk.document_id)
        ).all()
    )
    documents = session.scalars(
        select(Document)
        .where(Document.workspace_id == workspace_id)
        .order_by(Document.created_at.desc(), Document.id.desc())
    ).all()
    return [(document, int(counts.get(document.id, 0))) for document in documents]


def get_document(session: Session, workspace_id: UUID, document_id: UUID) -> Document:
    document = session.scalar(
        select(Document).where(Document.id == document_id, Document.workspace_id == workspace_id)
    )
    if document is None:
        raise KnowledgeError("document_not_found", "Document does not exist.")
    return document


def list_chunks(session: Session, workspace_id: UUID, document_id: UUID) -> list[DocumentChunk]:
    get_document(session, workspace_id, document_id)
    return list(
        session.scalars(
            select(DocumentChunk)
            .where(
                DocumentChunk.document_id == document_id,
                DocumentChunk.workspace_id == workspace_id,
            )
            .order_by(DocumentChunk.chunk_index)
        ).all()
    )


def delete_document(
    session: Session,
    workspace_id: UUID,
    document_id: UUID,
    *,
    temp_root: Path | None = None,
) -> None:
    document = get_document(session, workspace_id, document_id)
    session.execute(
        delete(DocumentChunk).where(
            DocumentChunk.document_id == document.id,
            DocumentChunk.workspace_id == workspace_id,
        )
    )
    remove_document_files(
        temp_root if temp_root is not None else configured_temp_root(),
        workspace_id,
        document.id,
    )
    session.delete(document)


def _metadata(
    filename: str,
    page: int | None,
    section: str | None,
    provider: EmbeddingProvider,
    version: str | None = None,
    effective: str | None = None,
) -> dict:
    space = space_of(provider)
    payload: dict[str, object] = {
        "filename": filename,
        "embedding_provider": space.provider,
        "embedding_model": space.model,
        "embedding_dimensions": space.dimensions,
        "embedding_version": space.version,
        "embedding_spaces": [
            {
                "provider": space.provider,
                "model": space.model,
                "dimensions": space.dimensions,
                "version": space.version,
            }
        ],
    }
    if page is not None:
        payload["page"] = page
    if section:
        payload["section"] = section
    if version:
        payload["version"] = version
    if effective:
        payload["effective_date"] = effective
    return payload


def _mark_failed(session: Session, document: Document, message: str) -> None:
    session.execute(
        delete(DocumentChunk).where(
            DocumentChunk.document_id == document.id,
            DocumentChunk.workspace_id == document.workspace_id,
        )
    )
    document.status = DocumentStatus.FAILED.value
    document.error_detail = " ".join(message.split())[:500]
    document.updated_at = datetime.now(timezone.utc)
    session.flush()


def _ensure_chunk_settings(settings: Settings) -> None:
    if settings.rag_chunk_overlap >= settings.rag_chunk_size:
        raise KnowledgeConfigError(
            "chunking_not_configured",
            "RAG_CHUNK_OVERLAP must be smaller than RAG_CHUNK_SIZE.",
        )
