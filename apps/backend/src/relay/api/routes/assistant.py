"""Grounded questions. The workspace comes from the server context, not the body."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from relay.api.deps import (
    get_answer_model,
    get_capability_router,
    get_embedder,
    get_hybrid_synthesizer,
    get_session,
    get_structured_query_explainer,
    get_structured_query_planner,
)
from relay.api.errors import APIError
from relay.api.routes.documents import _api_error
from relay.api.workspace_context import WorkspaceContext, require_workspace
from relay.assistant.catalog import load_routing_catalog
from relay.assistant.context import (
    conversation_context_from_answer,
    infer_date_order,
    prepare_turn,
    resolve_conversation_context,
)
from relay.assistant.errors import AssistantError
from relay.assistant.http import to_query_response
from relay.assistant.router import CapabilityRouter, build_capability_router
from relay.assistant.schemas import AssistantAnswer
from relay.assistant.synthesis import HybridSynthesizer, answer_workspace_question
from relay.core.config import get_settings
from relay.knowledge.answer import answer_question
from relay.knowledge.embeddings import EmbeddingProvider
from relay.knowledge.errors import KnowledgeError
from relay.knowledge.grounding import AnswerGenerator
from relay.schemas.assistant_query import AssistantQueryRequest, AssistantQueryResponse
from relay.schemas.knowledge import AnswerView, CitationView, ConflictView, QuestionBody, RetrievalHitView
from relay.structured.errors import StructuredError
from relay.structured.query.llm import StructuredAnswerExplainer, StructuredQueryPlanner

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


@router.post("/assistant/query", response_model=AssistantQueryResponse)
def post_assistant_query(
    body: AssistantQueryRequest,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
    embedder: EmbeddingProvider | None = Depends(get_embedder),
    capability_router: CapabilityRouter | None = Depends(get_capability_router),
    synthesizer: HybridSynthesizer | None = Depends(get_hybrid_synthesizer),
    planner: StructuredQueryPlanner | None = Depends(get_structured_query_planner),
    explainer: StructuredAnswerExplainer | None = Depends(get_structured_query_explainer),
) -> AssistantQueryResponse:
    catalog = load_routing_catalog(session, context.workspace_id)
    previous = resolve_conversation_context(body.conversation_context, catalog)
    followed_up = _followed_up(body.question, previous)
    date_order = infer_date_order(body.question, previous)
    try:
        active_router = capability_router or build_capability_router(get_settings())
        result = answer_workspace_question(
            session,
            context.workspace_id,
            body.question,
            router=active_router,
            catalog=catalog,
            embedder=embedder,
            planner=planner,
            explainer=explainer,
            synthesizer=synthesizer,
            settings=get_settings(),
            date_order=date_order,
            memory=previous.structured_memory if previous is not None else None,
            conversation=previous,
        )
    except AssistantError as exc:
        raise _assistant_api_error(exc) from exc
    except KnowledgeError as exc:
        raise _api_error(exc) from exc
    except StructuredError as exc:
        raise _structured_api_error(exc) from exc
    except Exception as exc:
        raise APIError(
            500,
            "assistant_failed",
            "The assistant could not complete this question.",
        ) from exc

    if not isinstance(result, AssistantAnswer) or not str(result.answer or "").strip():
        raise APIError(
            502,
            "invalid_assistant_response",
            "The assistant returned an unusable answer.",
        )

    next_context = conversation_context_from_answer(
        result,
        user_question=body.question,
        previous=previous,
        followed_up=followed_up,
    )
    return to_query_response(result, next_context)


def _followed_up(question: str, previous) -> bool:
    if previous is None:
        return False
    return prepare_turn(question, previous).kind in {
        "reference",
        "continuation",
        "structured_follow_up",
        "clarification",
        "unresolved",
    }


def _assistant_api_error(exc: AssistantError) -> APIError:
    status = exc.status_code if exc.status_code is not None else 400
    if status >= 500 and exc.code in {"invalid_model_output", "assistant_unavailable"}:
        status = exc.status_code or 502
    return APIError(status, exc.code, exc.message)


def _structured_api_error(exc: StructuredError) -> APIError:
    if exc.status_code is not None:
        return APIError(exc.status_code, exc.code, exc.message)
    return APIError(400, exc.code, exc.message)
