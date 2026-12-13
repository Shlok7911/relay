"""Ask one question against the caller's workspace documents."""

from uuid import UUID

from sqlalchemy.orm import Session

from relay.core.config import Settings, get_settings
from relay.knowledge.chat import build_answer_generator
from relay.knowledge.embeddings import EmbeddingProvider, build_embedding_provider, require_dimensions
from relay.knowledge.errors import KnowledgeError
from relay.knowledge.grounding import AnswerGenerator, GroundedAnswer, answer_from_hits
from relay.knowledge.retrieve import search_chunks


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
    model = generator if generator is not None else build_answer_generator(active)
    vector = require_dimensions(provider.embed_query(cleaned))
    hits = search_chunks(session, workspace_id, vector, limit=active.rag_top_k)
    return answer_from_hits(cleaned, hits, threshold=active.rag_min_similarity, generator=model)
