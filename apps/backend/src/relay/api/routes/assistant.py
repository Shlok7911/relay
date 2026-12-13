"""Grounded questions. The workspace comes from the server context, not the body."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from relay.api.deps import get_answer_model, get_embedder, get_session
from relay.api.routes.documents import _api_error
from relay.api.workspace_context import WorkspaceContext, require_workspace
from relay.knowledge.answer import answer_question
from relay.knowledge.embeddings import EmbeddingProvider
from relay.knowledge.errors import KnowledgeError
from relay.knowledge.grounding import AnswerGenerator
from relay.schemas.knowledge import AnswerView, CitationView, QuestionBody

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
            )
            for item in result.citations
        ],
        inferences=list(result.inferences),
    )
