"""Run one assistant turn through the compiled conversation graph."""

from __future__ import annotations

import time
from uuid import UUID

from sqlalchemy.orm import Session

from relay.assistant.graph.state import GraphContext
from relay.assistant.graph.workflow import build_conversation_graph
from relay.assistant.router import CapabilityRouter
from relay.assistant.schemas import AssistantAnswer, ConversationContext, ExecutionReport, NodeRecord, RoutingCatalog
from relay.assistant.synthesis import HybridSynthesizer
from relay.core.config import Settings
from relay.knowledge.embeddings import EmbeddingProvider
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.llm import StructuredAnswerExplainer, StructuredQueryPlanner
from relay.structured.query.plan import DateOrder

_GRAPH = None
_RECURSION_LIMIT = 12


def conversation_graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_conversation_graph()
    return _GRAPH


def run_conversation(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    router: CapabilityRouter,
    catalog: RoutingCatalog | None = None,
    embedder: EmbeddingProvider | None = None,
    retrieve_documents=None,
    query_structured=None,
    planner: StructuredQueryPlanner | None = None,
    explainer: StructuredAnswerExplainer | None = None,
    synthesizer: HybridSynthesizer | None = None,
    settings: Settings | None = None,
    date_order: DateOrder | None = None,
    memory: StructuredMemory | None = None,
    parallel: bool = True,
    conversation: ConversationContext | None = None,
) -> AssistantAnswer:
    """Execute the graph and attach a workspace-safe execution report."""

    started = time.perf_counter()
    context = GraphContext(
        session=session,
        workspace_id=workspace_id,
        router=router,
        catalog=catalog,
        embedder=embedder,
        retrieve_documents=retrieve_documents,
        query_structured=query_structured,
        planner=planner,
        explainer=explainer,
        synthesizer=synthesizer,
        settings=settings,
        date_order=date_order,
        memory=memory,
        parallel=parallel,
        conversation=conversation,
    )
    final = conversation_graph().invoke(
        {"user_question": question, "conversation": conversation},
        context=context,
        config={"recursion_limit": _RECURSION_LIMIT},
    )
    state = final if isinstance(final, dict) else final.model_dump()
    answer = state.get("answer") if isinstance(state, dict) else final.answer
    if not isinstance(answer, AssistantAnswer) or not str(answer.answer or "").strip():
        from relay.assistant.errors import AssistantError

        raise AssistantError(
            "invalid_assistant_response",
            "The assistant returned an unusable answer.",
            status_code=502,
        )
    report = _report(state if isinstance(state, dict) else final, (time.perf_counter() - started) * 1000)
    return answer.model_copy(update={"execution": report})


def _report(state: dict | object, duration_ms: float) -> ExecutionReport:
    if isinstance(state, dict):
        traces = state.get("traces") or ()
        branch = state.get("branch") or "clarify"
        validation = state.get("validation_status") or "passed"
        continuity = state.get("continuity") or "fresh"
        reason = state.get("abstention_reason")
        retries = int(state.get("retry_count") or 0)
        codes = state.get("error_codes") or ()
    else:
        traces = state.traces
        branch = state.branch
        validation = state.validation_status or "passed"
        continuity = state.continuity
        reason = state.abstention_reason
        retries = state.retry_count
        codes = state.error_codes
    records = tuple(NodeRecord.model_validate(item) for item in traces)
    return ExecutionReport(
        branch=str(branch),
        nodes=tuple(item.node for item in records),
        records=records,
        retry_count=retries,
        duration_ms=round(duration_ms, 3),
        validation_status=str(validation),
        continuity=str(continuity),
        abstention_reason=reason,
        error_codes=tuple(codes),
    )
