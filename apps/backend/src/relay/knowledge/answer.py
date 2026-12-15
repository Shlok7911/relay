"""Ask one question against the caller's workspace documents."""

import time
from dataclasses import dataclass, replace
from uuid import UUID

from sqlalchemy.orm import Session

from relay.core.config import Settings, get_settings
from relay.knowledge.chat import build_answer_generator
from relay.knowledge.citations import confirm_stored_citations
from relay.knowledge.embeddings import EmbeddingProvider, build_embedding_provider, require_dimensions
from relay.knowledge.errors import KnowledgeError
from relay.knowledge.grounding import AnswerGenerator, GroundedAnswer, answer_from_hits, select_evidence
from relay.knowledge.retrieve import RetrievalFilter, RetrievedChunk, search_chunks
from relay.knowledge.spaces import assert_can_retrieve, space_of


@dataclass(frozen=True)
class DocumentEvidenceResult:
    """Retrieved passages with citation metadata. No generated answer."""

    question: str
    hits: tuple[RetrievedChunk, ...]
    evidence: tuple[RetrievedChunk, ...]
    sources_retrieved: int
    retrieval_ms: float
    retrieval_method: str
    reranked: bool
    threshold: float


def answer_question(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    embedder: EmbeddingProvider | None = None,
    generator: AnswerGenerator | None = None,
    settings: Settings | None = None,
) -> GroundedAnswer:
    cleaned = _require_question(question)
    active = settings if settings is not None else get_settings()
    hits, retrieval_ms, provider_settings = _retrieve_hits(
        session,
        workspace_id,
        cleaned,
        embedder=embedder,
        settings=active,
    )
    model = generator if generator is not None else build_answer_generator(active)
    answer = answer_from_hits(
        cleaned,
        hits,
        threshold=active.rag_min_similarity,
        generator=model,
        include_trace=active.rag_debug_retrieval,
    )
    answer = replace(
        answer,
        retrieval_ms=retrieval_ms,
        retrieval_method=provider_settings.rag_retrieval_mode,
        reranked=provider_settings.rag_rerank,
    )
    return confirm_stored_citations(session, workspace_id, answer)


def retrieve_document_evidence(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    embedder: EmbeddingProvider | None = None,
    settings: Settings | None = None,
    document_ids: tuple[UUID, ...] | None = None,
) -> DocumentEvidenceResult:
    """Retrieve and threshold workspace chunks without calling the answer model."""

    cleaned = _require_question(question)
    active = settings if settings is not None else get_settings()
    filters = RetrievalFilter(document_ids=document_ids) if document_ids else None
    hits, retrieval_ms, active = _retrieve_hits(
        session,
        workspace_id,
        cleaned,
        embedder=embedder,
        settings=active,
        filters=filters,
    )
    evidence = tuple(select_evidence(hits, active.rag_min_similarity))
    return DocumentEvidenceResult(
        question=cleaned,
        hits=tuple(hits),
        evidence=evidence,
        sources_retrieved=len(evidence),
        retrieval_ms=retrieval_ms,
        retrieval_method=active.rag_retrieval_mode,
        reranked=active.rag_rerank,
        threshold=active.rag_min_similarity,
    )


def _require_question(question: str) -> str:
    cleaned = question.strip()
    if not cleaned:
        raise KnowledgeError("question_required", "A question is required.")
    if len(cleaned) > 4000:
        raise KnowledgeError("question_too_long", "The question is too long.")
    return cleaned


def _retrieve_hits(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    embedder: EmbeddingProvider | None,
    settings: Settings,
    filters: RetrievalFilter | None = None,
) -> tuple[list[RetrievedChunk], float, Settings]:
    provider = embedder if embedder is not None else build_embedding_provider(settings)
    space = space_of(provider)
    assert_can_retrieve(session, workspace_id, space)
    vector = require_dimensions(provider.embed_query(question), space.dimensions)
    started = time.perf_counter()
    hits = search_chunks(
        session,
        workspace_id,
        vector,
        limit=settings.rag_top_k,
        space=space,
        query_text=question,
        mode=settings.rag_retrieval_mode,
        rerank=settings.rag_rerank,
        candidate_pool=settings.rag_candidate_pool,
        rrf_k=settings.rag_rrf_k,
        vector_weight=settings.rag_hybrid_vector_weight,
        lexical_weight=settings.rag_hybrid_lexical_weight,
        filters=filters,
    )
    retrieval_ms = (time.perf_counter() - started) * 1000
    return hits, retrieval_ms, settings
