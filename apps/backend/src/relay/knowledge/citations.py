"""Confirm a citation against the chunk that was actually stored.

The model never supplies the excerpt, the filename, or the chunk id. This
check still reloads the row so a deleted document, another workspace, or a
mismatched excerpt cannot remain attached to the answer.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from relay.knowledge.fields import document_version, effective_date, page_number, section_name
from relay.knowledge.grounding import (
    INSUFFICIENT_ANSWER,
    Citation,
    GroundedAnswer,
    ground_claims,
)
from relay.models.enums import DocumentStatus
from relay.models.knowledge import Document, DocumentChunk


def confirm_stored_citations(
    session: Session,
    workspace_id: UUID,
    answer: GroundedAnswer,
) -> GroundedAnswer:
    if not answer.citations:
        return answer
    stored = _load(session, workspace_id, answer.citations)
    refreshed: list[Citation] = []
    for citation in answer.citations:
        match = stored.get(citation.chunk_id)
        if match is None:
            continue
        chunk, document = match
        if chunk.document_id != citation.document_id or chunk.workspace_id != workspace_id:
            continue
        if document.workspace_id != workspace_id or document.status != DocumentStatus.READY.value:
            continue
        if chunk.content != citation.excerpt:
            continue
        metadata = chunk.chunk_metadata if isinstance(chunk.chunk_metadata, dict) else {}
        refreshed.append(
            Citation(
                marker=citation.marker,
                document_id=chunk.document_id,
                chunk_id=chunk.id,
                filename=document.filename,
                page=page_number(metadata),
                section=section_name(metadata),
                chunk_index=chunk.chunk_index,
                excerpt=chunk.content,
                similarity=citation.similarity,
                version=document_version(metadata),
                effective_date=effective_date(metadata),
            )
        )
    text, kept, inferences, conflicts = ground_claims(
        answer.answer,
        refreshed,
        answer.inferences,
        answer.conflicts,
    )
    if not kept:
        return GroundedAnswer(
            answer=INSUFFICIENT_ANSWER,
            insufficient_evidence=True,
            citations=(),
            inferences=(),
            conflicts=(),
            sources_retrieved=answer.sources_retrieved,
            retrieved=answer.retrieved,
            retrieval_ms=answer.retrieval_ms,
            retrieval_method=answer.retrieval_method,
            reranked=answer.reranked,
        )
    return GroundedAnswer(
        answer=text,
        insufficient_evidence=False,
        citations=kept,
        inferences=inferences,
        conflicts=conflicts,
        sources_retrieved=answer.sources_retrieved,
        retrieved=answer.retrieved,
        retrieval_ms=answer.retrieval_ms,
        retrieval_method=answer.retrieval_method,
        reranked=answer.reranked,
    )


def _load(session: Session, workspace_id: UUID, citations: tuple[Citation, ...]):
    chunk_ids = tuple(item.chunk_id for item in citations)
    rows = session.execute(
        select(DocumentChunk, Document)
        .join(
            Document,
            (Document.id == DocumentChunk.document_id)
            & (Document.workspace_id == DocumentChunk.workspace_id),
        )
        .where(
            DocumentChunk.workspace_id == workspace_id,
            Document.workspace_id == workspace_id,
            DocumentChunk.id.in_(chunk_ids),
            Document.status == DocumentStatus.READY.value,
        )
    ).all()
    return {chunk.id: (chunk, document) for chunk, document in rows}


