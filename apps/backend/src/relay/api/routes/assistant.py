"""Grounded questions. The workspace comes from the server context, not the body."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from relay.api.deps import get_answer_model, get_embedder, get_session
from relay.api.routes.documents import _api_error
from relay.api.workspace_context import WorkspaceContext, require_workspace
from relay.core.config import get_settings
from relay.knowledge.answer import answer_question
from relay.knowledge.embeddings import EmbeddingProvider
from relay.knowledge.errors import KnowledgeError
from relay.knowledge.grounding import AnswerGenerator
from relay.schemas.knowledge import AnswerView, CitationView, ConflictView, QuestionBody, RetrievalHitView

router = APIRouter(tags=["assistant"])


@router.post("/assistant/questions", response_model=AnswerView)
def post_question(
    body: QuestionBody,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
    embedder: EmbeddingProvider | None = Depends(get_embedder),
    generator: AnswerGenerator | None = Depends(get_answer_model),
) -> AnswerView:
    try:
        result = answer_question(
            session,
            context.workspace_id,
            body.question,
            embedder=embedder,
            generator=generator,
        )
    except KnowledgeError as exc:
        raise _api_error(exc) from exc
    threshold = get_settings().rag_min_similarity
    retrieval = None
    debug = result.retrieved is not None
    if debug:
        retrieval = [
            RetrievalHitView(
                rank=index,
                chunk_id=item.chunk_id,
                document_id=item.document_id,
                filename=item.filename,
                page=item.page,
                section=item.section,
                similarity=item.similarity,
                lexical_score=item.lexical_score,
                kept=item.similarity >= threshold,
                excerpt=item.content,
                method=item.method,
                rank_before=item.rank_before or None,
                rank_after=item.rank_after or index,
            )
            for index, item in enumerate(result.retrieved, start=1)
        ]
    return AnswerView(
        answer=result.answer,
        insufficient_evidence=result.insufficient_evidence,
        citations=[
            CitationView(
                marker=item.marker,
                document_id=item.document_id,
                chunk_id=item.chunk_id,
                filename=item.filename,
                page=item.page,
                section=item.section,
                chunk_index=item.chunk_index,
                excerpt=item.excerpt,
                similarity=item.similarity,
                version=item.version,
                effective_date=item.effective_date,
            )
            for item in result.citations
        ],
        inferences=list(result.inferences),
        sources_retrieved=result.sources_retrieved,
        conflicts=[ConflictView(summary=item.summary, markers=list(item.markers)) for item in result.conflicts],
        retrieval=retrieval,
        retrieval_ms=result.retrieval_ms if debug else None,
        retrieval_method=result.retrieval_method if debug else None,
        reranked=result.reranked if debug else None,
    )
