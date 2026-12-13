"""Ask one question against the caller's workspace documents."""

import time
from dataclasses import replace
from uuid import UUID

from sqlalchemy.orm import Session

from relay.core.config import Settings, get_settings
from relay.knowledge.chat import build_answer_generator
from relay.knowledge.citations import confirm_stored_citations
from relay.knowledge.embeddings import EmbeddingProvider, build_embedding_provider, require_dimensions
from relay.knowledge.errors import KnowledgeError
from relay.knowledge.grounding import AnswerGenerator, GroundedAnswer, answer_from_hits
from relay.knowledge.retrieve import search_chunks
from relay.knowledge.spaces import assert_can_retrieve, space_of


def answer_question(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    embedder: EmbeddingProvider | None = None,
    generator: AnswerGenerator | None = None,
    settings: Settings | None = None,
) -> GroundedAnswer:
    cleaned = question.strip()
    if not cleaned:
        raise KnowledgeError("question_required", "A question is required.")
    if len(cleaned) > 4000:
        raise KnowledgeError("question_too_long", "The question is too long.")
    active = settings if settings is not None else get_settings()
    provider = embedder if embedder is not None else build_embedding_provider(active)
    space = space_of(provider)
    assert_can_retrieve(session, workspace_id, space)
    model = generator if generator is not None else build_answer_generator(active)
    vector = require_dimensions(provider.embed_query(cleaned), space.dimensions)
    started = time.perf_counter()
    hits = search_chunks(
        session,
        workspace_id,
        vector,
        limit=active.rag_top_k,
        space=space,
        query_text=cleaned,
        mode=active.rag_retrieval_mode,
        rerank=active.rag_rerank,
        candidate_pool=active.rag_candidate_pool,
        rrf_k=active.rag_rrf_k,
        vector_weight=active.rag_hybrid_vector_weight,
        lexical_weight=active.rag_hybrid_lexical_weight,
    )
    retrieval_ms = (time.perf_counter() - started) * 1000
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
        retrieval_method=active.rag_retrieval_mode,
        reranked=active.rag_rerank,
    )
    return confirm_stored_citations(session, workspace_id, answer)
