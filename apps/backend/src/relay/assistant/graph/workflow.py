"""LangGraph conversation workflow.

Nodes call the existing router, retrieval, structured-query, and synthesis
services. The graph decides the order and records the path. It does not plan
SQL, approve relationships, or invent evidence.
"""

from __future__ import annotations

import time
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from relay.assistant.conflicts import classify_conflicts
from relay.assistant.context import expand_question, infer_date_order, is_follow_up, resolve_conversation_context
from relay.assistant.evidence import pack_orchestration_evidence
from relay.assistant.graph.state import GraphBranch, GraphContext, GraphState
from relay.assistant.orchestrator import execute_routed, select_route
from relay.core.logging import get_logger
from relay.structured.query.continuity import clean_memory
from relay.structured.relationships.business import route_label

logger = get_logger(__name__)

# One extra try after a dropped connection. Not a loop back into routing.
_CAPABILITY_ATTEMPTS = 2
_NODE_ORDER = (
    "load_context",
    "route",
    "documents",
    "structured",
    "cross_dataset",
    "hybrid",
    "clarify",
    "validate_evidence",
    "synthesize",
    "validate_answer",
)


def build_conversation_graph():
    """Compile the conversation graph once. Services arrive on each invoke via context."""

    graph = StateGraph(GraphState, context_schema=GraphContext)
    graph.add_node("load_context", load_context)
    graph.add_node("route", route_request)
    graph.add_node("documents", execute_documents)
    graph.add_node("structured", execute_structured)
    graph.add_node("cross_dataset", execute_cross_dataset)
    graph.add_node("hybrid", execute_hybrid)
    graph.add_node("clarify", execute_clarification)
    graph.add_node("validate_evidence", validate_evidence)
    graph.add_node("synthesize", synthesize_answer)
    graph.add_node("validate_answer", validate_answer)
    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "route")
    graph.add_conditional_edges(
        "route",
        choose_branch,
        {
            "documents": "documents",
            "structured": "structured",
            "cross_dataset": "cross_dataset",
            "hybrid": "hybrid",
            "clarify": "clarify",
        },
    )
    for name in ("documents", "structured", "cross_dataset", "hybrid", "clarify"):
        graph.add_edge(name, "validate_evidence")
    graph.add_edge("validate_evidence", "synthesize")
    graph.add_edge("synthesize", "validate_answer")
    graph.add_edge("validate_answer", END)
    return graph.compile()


def choose_branch(state: GraphState) -> GraphBranch:
    return state.branch


def load_context(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    started = time.perf_counter()
    ctx = runtime.context
    catalog = ctx.catalog
    if catalog is None:
        from relay.assistant.catalog import load_routing_catalog

        catalog = load_routing_catalog(ctx.session, ctx.workspace_id)
        ctx.catalog = catalog
    incoming = state.conversation if state.conversation is not None else ctx.conversation
    resolved = resolve_conversation_context(incoming, catalog)
    user_question = state.user_question.strip()
    if resolved is not None:
        normalized = expand_question(user_question, resolved)
        memory = resolved.structured_memory
        date_order = ctx.date_order if ctx.date_order is not None else infer_date_order(user_question, resolved)
    else:
        normalized = user_question
        memory = clean_memory(ctx.memory)
        date_order = ctx.date_order
    continuity = _continuity(user_question, normalized, resolved)
    return _stamp(
        state,
        "load_context",
        started,
        {
            "normalized_question": normalized,
            "conversation": resolved,
            "memory": memory,
            "date_order": date_order,
            "continuity": continuity,
        },
        outcome=continuity,
        workspace_id=ctx.workspace_id,
    )


def route_request(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    started = time.perf_counter()
    ctx = runtime.context
    assert ctx.catalog is not None
    routing = select_route(
        ctx.session,
        ctx.workspace_id,
        state.normalized_question,
        router=ctx.router,
        catalog=ctx.catalog,
        memory=state.memory,
    )
    branch = _branch(routing.route, state.normalized_question, state.memory)
    return _stamp(
        state,
        "route",
        started,
        {"routing": routing, "branch": branch},
        outcome=branch,
        workspace_id=ctx.workspace_id,
    )


def execute_documents(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    return _execute(state, runtime, "documents")


def execute_structured(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    return _execute(state, runtime, "structured")


def execute_cross_dataset(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """Same structured executor. The branch name records that a relationship may be involved."""

    return _execute(state, runtime, "cross_dataset")


def execute_hybrid(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    return _execute(state, runtime, "hybrid")


def execute_clarification(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    return _execute(state, runtime, "clarify")


def validate_evidence(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    started = time.perf_counter()
    result = state.orchestration
    notes: list[str] = []
    codes = list(state.error_codes)
    if result is None:
        notes.append("missing_execution")
    else:
        pack = pack_orchestration_evidence(result)
        classify_conflicts(pack)
        if result.document_error is not None:
            notes.append("document_failed")
            codes.append(result.document_error.code)
        if result.structured_error is not None:
            notes.append("structured_failed")
            codes.append(result.structured_error.code)
        if result.routing.route == "documents" and (result.document_evidence is None or not result.document_evidence.items):
            notes.append("no_document_evidence")
        if result.routing.route == "hybrid" and (result.document_error or result.structured_error):
            notes.append("partial")
    outcome = ",".join(notes) if notes else "ready"
    return _stamp(
        state,
        "validate_evidence",
        started,
        {"evidence_notes": tuple(notes), "error_codes": tuple(dict.fromkeys(codes))},
        outcome=outcome,
        workspace_id=runtime.context.workspace_id,
    )


def synthesize_answer(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    started = time.perf_counter()
    from relay.assistant.synthesis import compose_assistant_answer

    ctx = runtime.context
    assert state.orchestration is not None
    answer = compose_assistant_answer(
        state.orchestration,
        synthesizer=ctx.synthesizer,
        settings=ctx.settings,
        session=ctx.session,
        workspace_id=ctx.workspace_id,
    )
    reason = _abstention_reason(answer)
    return _stamp(
        state,
        "synthesize",
        started,
        {"answer": answer, "abstention_reason": reason},
        outcome=answer.status,
        workspace_id=ctx.workspace_id,
    )


def validate_answer(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """Last gate. Restores a structured answer the model rewrote, and drops unknown citations."""

    started = time.perf_counter()
    from relay.assistant.validate import confirm_answer_citations

    ctx = runtime.context
    answer = state.answer
    notes: list[str] = []
    if answer is None or not str(getattr(answer, "answer", "") or "").strip():
        notes.append("empty_answer")
        return _stamp(
            state,
            "validate_answer",
            started,
            {"validation_status": "failed", "validation_notes": tuple(notes)},
            outcome="failed",
            status="error",
            workspace_id=ctx.workspace_id,
        )

    updates: dict[str, Any] = {}
    structured = answer.structured_evidence
    prepared = structured.prepared_answer if structured is not None else None
    if (
        answer.route == "structured_data"
        and prepared
        and answer.status in {"answered", "clarification_needed", "unsupported", "insufficient_evidence"}
        and answer.answer != prepared
    ):
        updates["answer"] = prepared
        updates["used_fallback"] = True
        notes.append("restored_structured_answer")

    citations = answer.citations
    if citations and answer.document_evidence is not None:
        allowed = {item.chunk_id for item in answer.document_evidence.items}
        kept = tuple(item for item in citations if item.chunk_id in allowed)
        if len(kept) != len(citations):
            citations = kept
            updates["citations"] = kept
            updates["dropped_claims"] = True
            notes.append("dropped_unknown_citation")
    if citations and ctx.session is not None and hasattr(ctx.session, "execute"):
        confirmed = confirm_answer_citations(ctx.session, ctx.workspace_id, citations)
        if confirmed != citations:
            updates["citations"] = confirmed
            updates["dropped_claims"] = True
            notes.append("citation_not_in_workspace")
            if not confirmed and answer.route == "documents":
                updates["status"] = "insufficient_evidence"
                updates["used_fallback"] = True

    revised = answer.model_copy(update=updates) if updates else answer
    status = "corrected" if notes else "passed"
    return _stamp(
        state,
        "validate_answer",
        started,
        {
            "answer": revised,
            "validation_status": status,
            "validation_notes": tuple(notes),
            "abstention_reason": _abstention_reason(revised),
        },
        outcome=status,
        workspace_id=ctx.workspace_id,
    )


def _execute(state: GraphState, runtime: Runtime[GraphContext], node: str) -> dict[str, Any]:
    started = time.perf_counter()
    ctx = runtime.context
    assert state.routing is not None
    result, retries = execute_routed(
        ctx.session,
        ctx.workspace_id,
        state.normalized_question,
        state.routing,
        embedder=ctx.embedder,
        retrieve_documents=ctx.retrieve_documents,
        query_structured=ctx.query_structured,
        planner=ctx.planner,
        explainer=ctx.explainer,
        settings=ctx.settings,
        date_order=state.date_order,
        memory=state.memory,
        parallel=ctx.parallel,
        attempts=_CAPABILITY_ATTEMPTS,
    )
    outcome = result.routing.route
    if result.document_error is not None or result.structured_error is not None:
        outcome = "partial"
    return _stamp(
        state,
        node,
        started,
        {"orchestration": result, "retry_count": state.retry_count + retries},
        outcome=outcome,
        retries=retries,
        workspace_id=ctx.workspace_id,
    )


def _branch(route: str, question: str, memory: Any) -> GraphBranch:
    if route == "documents":
        return "documents"
    if route == "hybrid":
        return "hybrid"
    if route in {"clarification", "unsupported"}:
        return "clarify"
    clause = question
    if "\nFollow-up:" in question:
        clause = question.split("\nFollow-up:", 1)[1].strip()
        if memory is not None and getattr(memory, "relationship_ids", None):
            return "cross_dataset"
    if "\nUser clarification:" in question:
        return "structured"
    if route_label(clause) is not None:
        return "cross_dataset"
    return "structured"


def _continuity(user_question: str, normalized: str, resolved: Any) -> str:
    if "\nUser clarification:" in normalized:
        return "clarification"
    if "\nFollow-up:" in normalized:
        return "follow_up"
    original = (resolved.original_question or "") if resolved is not None else ""
    if original and is_follow_up(user_question, original):
        return "follow_up"
    return "fresh"


def _abstention_reason(answer: Any) -> str | None:
    status = getattr(answer, "status", None)
    if status == "clarification_needed":
        routing = getattr(answer, "routing", None)
        question = getattr(routing, "clarification_question", None) if routing is not None else None
        structured = getattr(answer, "structured_evidence", None)
        if not question and structured is not None:
            question = structured.clarification_question
        return question or "clarification_needed"
    if status in {"insufficient_evidence", "unsupported", "provider_error"}:
        return status
    return None


def _stamp(
    state: GraphState,
    node: str,
    started: float,
    update: dict[str, Any],
    *,
    outcome: str,
    workspace_id: Any,
    status: str = "ok",
    retries: int = 0,
) -> dict[str, Any]:
    duration_ms = (time.perf_counter() - started) * 1000
    record = {
        "node": node,
        "duration_ms": round(duration_ms, 3),
        "status": status,
        "retries": retries,
        "outcome": outcome[:120],
    }
    logger.info(
        "assistant graph node=%s workspace=%s duration_ms=%.1f status=%s outcome=%s retries=%s",
        node,
        workspace_id,
        duration_ms,
        status,
        record["outcome"],
        retries,
    )
    update["traces"] = (*state.traces, record)
    return update


def node_names() -> tuple[str, ...]:
    return _NODE_ORDER
