"""Knowledge library routes. Every query uses the server workspace context."""

from uuid import UUID

from fastapi import APIRouter, Depends, File, Response, UploadFile
from sqlalchemy.orm import Session

from relay.api.deps import get_embedder, get_session
from relay.api.errors import APIError
from relay.api.workspace_context import WorkspaceContext, require_workspace
from relay.core.config import get_settings
from relay.ingestion.storage import configured_temp_root
from relay.knowledge.embeddings import EmbeddingProvider
from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.knowledge.fields import page_number, section_name
from relay.knowledge.pipeline import (
    delete_document,
    get_document,
    ingest_document,
    list_chunks,
    list_documents,
)
from relay.schemas.knowledge import ChunkListView, ChunkView, DocumentListView, DocumentView

router = APIRouter(tags=["documents"])


@router.get("/documents", response_model=DocumentListView)
def get_documents(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> DocumentListView:
    rows = list_documents(session, context.workspace_id)
    return DocumentListView(documents=[_view(document, count) for document, count in rows])


@router.post("/documents", response_model=DocumentView, status_code=201)
def post_document(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
    file: UploadFile = File(...),
    embedder: EmbeddingProvider | None = Depends(get_embedder),
) -> DocumentView:
    payload = file.file.read(get_settings().upload_max_bytes + 1)
    try:
        document = ingest_document(
            session,
            context.workspace_id,
            file.filename or "",
            payload,
            embedder=embedder,
            temp_root=configured_temp_root(),
        )
    except KnowledgeError as exc:
        raise _api_error(exc) from exc
    count = 0 if document.status != "ready" else len(list_chunks(session, context.workspace_id, document.id))
    return _view(document, count)


@router.get("/documents/{document_id}", response_model=DocumentView)
def get_document_route(
    document_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> DocumentView:
    try:
        document = get_document(session, context.workspace_id, document_id)
    except KnowledgeError as exc:
        raise _api_error(exc) from exc
    count = len(list_chunks(session, context.workspace_id, document.id))
    return _view(document, count)


@router.get("/documents/{document_id}/chunks", response_model=ChunkListView)
def get_document_chunks(
    document_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> ChunkListView:
    try:
        chunks = list_chunks(session, context.workspace_id, document_id)
    except KnowledgeError as exc:
        raise _api_error(exc) from exc
    return ChunkListView(
        document_id=document_id,
        chunks=[
            ChunkView(
                id=chunk.id,
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                page=page_number(chunk.chunk_metadata),
                section=section_name(chunk.chunk_metadata),
            )
            for chunk in chunks
        ],
    )


@router.delete("/documents/{document_id}", status_code=204)
def delete_document_route(
    document_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> Response:
    try:
        delete_document(
            session,
            context.workspace_id,
            document_id,
            temp_root=configured_temp_root(),
        )
    except KnowledgeError as exc:
        raise _api_error(exc) from exc
    return Response(status_code=204)


def _view(document, chunk_count: int) -> DocumentView:
    return DocumentView(
        id=document.id,
        filename=document.filename,
        content_type=document.content_type,
        file_size=document.file_size,
        status=document.status,
        error_detail=document.error_detail,
        chunk_count=chunk_count,
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


def _api_error(exc: KnowledgeError) -> APIError:
    if exc.code == "embedding_space_incompatible":
        return APIError(409, exc.code, exc.message)
    if isinstance(exc, KnowledgeConfigError):
        return APIError(503, exc.code, exc.message)
    if exc.code == "too_large":
        return APIError(413, exc.code, exc.message)
    if exc.code == "document_not_found":
        return APIError(404, exc.code, exc.message)
    if exc.code in {"embedding_unavailable", "assistant_unavailable", "invalid_model_output"}:
        return APIError(502, exc.code, exc.message)
    return APIError(400, exc.code, exc.message)
