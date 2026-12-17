"""LangGraph conversation workflow.

Nodes call the existing router, retrieval, structured-query, and synthesis
services. The graph decides the order and records the path. It does not plan
SQL, approve relationships, or invent evidence.
"""

from __future__ import annotations

import re
import time
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from relay.assistant.conflicts import classify_conflicts
from relay.assistant.context import (
    infer_date_order,
    prefer_established_documents,
    prepare_turn,
    resolve_conversation_context,
)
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
    prepared = prepare_turn(user_question, resolved)
    if prepared.use_memory and resolved is not None:
        memory = resolved.structured_memory
    elif resolved is None:
        memory = clean_memory(ctx.memory)
    else:
        memory = None
    date_order = ctx.date_order if ctx.date_order is not None else infer_date_order(user_question, resolved)
    return _stamp(
        state,
        "load_context",
        started,
        {
            "normalized_question": prepared.retrieval_question,
            "latest_question": prepared.latest_question,
            "scope_note": prepared.scope_note,
            "scope_kind": prepared.kind,
            "conversation": resolved,
            "memory": memory,
            "date_order": date_order,
            "continuity": prepared.continuity,
        },
        outcome=prepared.continuity,
        workspace_id=ctx.workspace_id,
    )


def route_request(state: GraphState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    started = time.perf_counter()
    ctx = runtime.context
    assert ctx.catalog is not None
    if state.scope_kind == "unresolved":
        from relay.assistant.schemas import RoutingDecision

        routing = RoutingDecision(
            route="clarification",
            interpreted_intent="The reference does not identify one person or organisation.",
            required_capabilities=(),
            clarification_question=state.scope_note or "Which person do you mean?",
            reasoning_summary=(
                "A pronoun or reference did not match one person or organisation from the recent question. "
                "No record was guessed."
            ),
        )
        return _stamp(
            state,
            "route",
            started,
            {"routing": routing, "branch": "clarify"},
            outcome="clarify",
            workspace_id=ctx.workspace_id,
        )
    routing = select_route(
        ctx.session,
        ctx.workspace_id,
        state.normalized_question,
        router=ctx.router,
        catalog=ctx.catalog,
        memory=state.memory,
    )
    routing = prefer_established_documents(
        state.latest_question or state.user_question,
        state.conversation,
        routing,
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
    result = state.orchestration
    if state.scope_kind == "clarification" and state.latest_question:
        result = result.model_copy(
            update={"question": state.latest_question, "scope_note": state.scope_note}
        )
    elif state.scope_kind not in {"structured_follow_up", "clarification"} and state.latest_question:
        result = result.model_copy(
            update={
                "question": state.latest_question,
                "scope_note": state.scope_note,
            }
        )
    elif state.scope_note:
        result = result.model_copy(update={"scope_note": state.scope_note})
    answer = compose_assistant_answer(
        result,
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
    from relay.structured.query.llm import internal_plan_wording

    if (
        answer.route == "structured_data"
        and prepared
        and not internal_plan_wording(prepared)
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
    if revised.route in {"documents", "hybrid"} and state.orchestration is not None and state.scope_kind != "structured_follow_up":
        from relay.assistant.entities import department_head_names, department_head_options, refine_entity_answer
        from relay.assistant.evidence import pack_orchestration_evidence
        from relay.assistant.schemas import citation_from_item

        pack = pack_orchestration_evidence(state.orchestration)
        if state.latest_question:
            pack = pack.model_copy(update={"question": state.latest_question, "scope_note": state.scope_note})
        scoped, scope_notes = refine_entity_answer(
            state.latest_question or state.user_question,
            revised.answer,
            pack,
            kind=state.scope_kind,
        )
        if scoped != revised.answer or "department_head" in scope_notes or "ambiguous_entity" in scope_notes or "role_unknown" in scope_notes or "role_identity" in scope_notes or "population_discrepancy" in scope_notes:
            update: dict[str, Any] = {"answer": scoped, "used_fallback": True}
            if "role_unknown" in scope_notes or "role_identity" in scope_notes:
                update["status"] = "answered" if "role_identity" in scope_notes else "insufficient_evidence"
                update["limitations"] = ()
                update["missing_evidence"] = ()
                update["conflicts"] = tuple(
                    item
                    for item in revised.conflicts
                    if item.classification not in {"missing_evidence", "unresolved_ambiguity"}
                )
                update["inferences"] = ()
                if revised.structured_evidence is not None:
                    update["structured_evidence"] = revised.structured_evidence.model_copy(
                        update={
                            "interpreted_intent": None,
                            "sources": (),
                            "columns_used": (),
                            "column_ids": (),
                            "applied_filters": (),
                        }
                    )
                    update["structured_sources"] = ()
                if "role_identity" in scope_notes:
                    person = scoped.split(" is the ", 1)[0].strip()
                    update["citations"] = tuple(
                        item for item in revised.citations if person and person in (item.excerpt or "")
                    )
                else:
                    update["citations"] = ()
            if "department_head" in scope_notes:
                update["status"] = "answered"
                update["limitations"] = ()
                update["missing_evidence"] = ()
                update["conflicts"] = tuple(
                    item for item in revised.conflicts if item.classification != "missing_evidence"
                )
                named = tuple(item for item in revised.citations if _citation_names_answer(item.excerpt, scoped))
                if not named:
                    person = scoped.split(" is the department head for ", 1)[0].strip()
                    named = _citations_for_names(pack, (person,), citation_from_item)
                update["citations"] = named
            if "population_discrepancy" in scope_notes:
                update["status"] = "answered"
                update["conflicts"] = tuple(
                    item
                    for item in revised.conflicts
                    if item.classification not in {"missing_evidence", "unresolved_ambiguity", "apparent_discrepancy"}
                )
            if "ambiguous_entity" in scope_notes:
                update["status"] = "clarification_needed"
                update["limitations"] = ()
                update["missing_evidence"] = ()
                options = department_head_options(pack)
                if revised.routing is not None and options:
                    update["routing"] = revised.routing.model_copy(
                        update={
                            "clarification_question": scoped,
                            "clarification_options": options,
                        }
                    )
                if not revised.citations:
                    update["citations"] = _citations_for_names(pack, department_head_names(pack), citation_from_item)
            revised = revised.model_copy(update=update)
            notes.extend(scope_notes)
        if state.scope_kind == "independent":
            from relay.assistant.entities import is_profile_question, requested_attribute

            latest = state.latest_question or state.user_question
            if is_profile_question(latest) and requested_attribute(latest) is None:
                kept = tuple(
                    item
                    for item in revised.limitations
                    if not (
                        any(phrase in item.lower() for phrase in ("not established", "not specified", "not included"))
                        and any(word in item.lower() for word in ("email", "phone", "responsib", "reporting"))
                    )
                )
                if kept != revised.limitations:
                    revised = revised.model_copy(update={"limitations": kept})
                    notes.append("omitted_unasked_gap")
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


def _citations_for_names(pack: Any, names: tuple[str, ...], citation_from_item: Any) -> tuple:
    if pack.documents is None or not names:
        return ()
    chosen = [
        item
        for item in pack.documents.items
        if item.kept and any(name and name in item.excerpt for name in names)
    ]
    return tuple(citation_from_item(item) for item in chosen)


def _citation_names_answer(excerpt: str, answer: str) -> bool:
    """Keep a document citation only when it names the person in the answer."""

    match = re.match(r"^(.+?) is the department head for ", answer.strip())
    if match is None:
        return True
    name = match.group(1).strip()
    return bool(name and name in (excerpt or ""))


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
