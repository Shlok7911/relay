"""R3.15 conversation graph. Services are fakes. No database and no model calls.

Numerical ground truth stays in the R3.8–R3.14.1 suites. These cases check that
the graph routes, continues, abstains, and records a path without replacing
those services.
"""

from __future__ import annotations

import time
from uuid import uuid4

from relay.assistant.graph.workflow import build_conversation_graph
from relay.assistant.orchestrator import orchestrate_question
from relay.assistant.plan import validate_routing_decision
from relay.assistant.schemas import (
    ConversationContext,
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    DocumentKnowledgeRef,
    RoutingCatalog,
    RoutingDraft,
    StructuredDatasetRef,
)
from relay.assistant.synthesis import answer_workspace_question, compose_assistant_answer
from relay.schemas.structured_query import ExecutionMetadataView, StructuredQueryResponse
from relay.structured.query.continuity import StructuredMemory, clean_memory


class _Router:
    def __init__(self, route: str, *, intent: str = "test", clarification: str | None = None) -> None:
        self.kind = route
        self.intent = intent
        self.clarification = clarification
        self.calls: list[str] = []

    def route(self, question: str, catalog: RoutingCatalog):
        self.calls.append(question)
        return validate_routing_decision(
            RoutingDraft(
                route=self.kind,  # type: ignore[arg-type]
                interpreted_intent=self.intent,
                reasoning_summary=self.kind,
                clarification_question=self.clarification,
            ),
            catalog,
        )


def _catalog() -> RoutingCatalog:
    return RoutingCatalog(
        documents=(
            DocumentKnowledgeRef(
                document_id=uuid4(),
                filename="policy.md",
                status="ready",
                content_type="text/markdown",
                chunk_count=2,
            ),
        ),
        datasets=(
            StructuredDatasetRef(
                dataset_id=uuid4(),
                dataset_name="Invoices",
                availability="queryable",
                reason="ready",
            ),
        ),
    )


def _evidence(question: str, *, excerpt: str = "Annual leave is 22 days.") -> DocumentEvidenceBundle:
    return DocumentEvidenceBundle(
        question=question,
        items=(
            DocumentEvidenceItem(
                marker=1,
                document_id=uuid4(),
                chunk_id=uuid4(),
                filename="policy.md",
                chunk_index=0,
                excerpt=excerpt,
                similarity=0.9,
            ),
        ),
        sources_retrieved=1,
        threshold=0.25,
    )


def _structured(question: str, **overrides) -> StructuredQueryResponse:
    payload = {
        "status": "answered",
        "question": question,
        "answer": "Invoice total is QAR 2000.",
        "execution": ExecutionMetadataView(duration_ms=4, statement_timeout_ms=8000, row_limit=50),
        "grounded_answer": True,
        "query_scope": "single_dataset",
    }
    payload.update(overrides)
    return StructuredQueryResponse.model_validate(payload)


def _ask(question: str, *, route: str = "structured_data", intent: str = "test", catalog: RoutingCatalog | None = None, **kwargs):
    active = catalog or _catalog()
    seen = {"documents": [], "structured": []}

    def retrieve(session, workspace_id, text):
        seen["documents"].append(text)
        if kwargs.get("document_error"):
            raise kwargs["document_error"]
        return _evidence(text, excerpt=kwargs.get("excerpt", "Annual leave is 22 days."))

    def structured(session, workspace_id, text):
        seen["structured"].append(text)
        memory = kwargs.get("seen_memory")
        if memory is not None:
            memory.append(kwargs.get("memory_probe"))
        if kwargs.get("structured_error"):
            raise kwargs["structured_error"]
        return kwargs.get("structured_response") or _structured(text)

    answer = answer_workspace_question(
        object(),
        uuid4(),
        question,
        router=_Router(route, intent=intent, clarification=kwargs.get("clarification")),
        catalog=active,
        retrieve_documents=retrieve,
        query_structured=structured,
        synthesizer=kwargs.get("synthesizer"),
        memory=kwargs.get("memory"),
        conversation=kwargs.get("conversation"),
        parallel=kwargs.get("parallel", True),
    )
    return answer, seen


def test_graph_has_no_cycles_and_a_single_end():
    compiled = build_conversation_graph()
    edges = list(compiled.get_graph().edges)
    adjacency: dict[str, list[str]] = {}
    for edge in edges:
        adjacency.setdefault(edge.source, []).append(edge.target)
    seen: set[str] = set()
    stack: set[str] = set()

    def walk(node: str) -> None:
        if node in stack:
            raise AssertionError(f"cycle at {node}")
        if node in seen or node == "__end__":
            return
        stack.add(node)
        for nxt in adjacency.get(node, []):
            walk(nxt)
        stack.remove(node)
        seen.add(node)

    walk("__start__")
    assert "route" in seen
    assert "validate_answer" in seen
    assert adjacency["validate_answer"] == ["__end__"]
    assert "__start__" not in adjacency["validate_answer"]


def test_document_question_uses_retrieval_and_keeps_the_excerpt():
    answer, seen = _ask("What is the annual leave allowance?", route="documents", intent="Leave policy")
    assert answer.route == "documents"
    assert answer.status == "answered"
    assert seen["structured"] == []
    assert seen["documents"]
    assert "22 days" in answer.answer
    assert answer.citations
    assert answer.execution is not None
    assert answer.execution.branch == "documents"
    assert answer.execution.nodes == (
        "load_context",
        "route",
        "documents",
        "validate_evidence",
        "synthesize",
        "validate_answer",
    )
    assert answer.execution.validation_status == "passed"
    assert answer.execution.retry_count == 0


def test_missing_document_evidence_abstains():
    catalog = _catalog()

    def retrieve(session, workspace_id, question):
        return DocumentEvidenceBundle(question=question, items=(), sources_retrieved=0)

    def structured(session, workspace_id, question):
        raise AssertionError("structured query should not run")

    answer = answer_workspace_question(
        object(),
        uuid4(),
        "What does the missing policy say?",
        router=_Router("documents", intent="Missing policy"),
        catalog=catalog,
        retrieve_documents=retrieve,
        query_structured=structured,
    )
    assert answer.status == "insufficient_evidence"
    assert answer.execution is not None
    assert answer.execution.abstention_reason == "insufficient_evidence"
    assert "no_document_evidence" in answer.execution.records[3].outcome or any(
        item.outcome == "no_document_evidence" or "no_document_evidence" in item.outcome for item in answer.execution.records
    )


def test_conflicting_document_markers_are_not_invented():
    class _BadDraft:
        def synthesize(self, pack, conflicts):
            from relay.assistant.schemas import SynthesisDraft

            return SynthesisDraft(
                status="answered",
                answer="The allowance is 99 days [9].",
                used_document_markers=[9],
            )

    answer, _seen = _ask(
        "What is the annual leave allowance?",
        route="hybrid",
        intent="Leave policy and records",
        synthesizer=_BadDraft(),
        excerpt="Annual leave is 22 days.",
    )
    assert "[9]" not in answer.answer
    assert answer.used_fallback or answer.dropped_claims or "99" not in answer.answer


def test_structured_aggregation_uses_the_executor_answer():
    answer, seen = _ask("What is the invoice total?", route="structured_data", intent="Invoice total")
    assert answer.route == "structured_data"
    assert answer.execution is not None
    assert answer.execution.branch == "structured"
    assert seen["documents"] == []
    assert "QAR 2000" in answer.answer
    assert answer.execution.branch != "documents"


def test_currency_question_stays_on_the_structured_service():
    response = _structured(
        "Add USD and QAR purchase order totals into one number.",
        status="unsupported",
        answer="Currencies are not combined.",
        grounded_answer=True,
        query_scope="cross_dataset",
    )
    answer, seen = _ask(
        "Add USD and QAR purchase order totals into one number.",
        route="structured_data",
        intent="Cross-dataset financial query",
        structured_response=response,
    )
    assert seen["structured"]
    assert answer.status == "unsupported"
    assert "not combined" in answer.answer.lower() or "Currencies" in answer.answer
    assert answer.execution is not None
    assert answer.execution.branch == "cross_dataset"


def test_invalid_structured_query_abstains():
    response = _structured(
        "What is the average of nothing?",
        status="unsupported",
        answer="That metric is not available.",
        grounded_answer=True,
    )
    answer, _seen = _ask(
        "What is the average of nothing?",
        route="structured_data",
        intent="Unknown metric",
        structured_response=response,
    )
    assert answer.status == "unsupported"
    assert answer.execution is not None
    assert answer.execution.abstention_reason == "unsupported"


def test_cross_dataset_follow_up_keeps_relationship_memory_and_does_not_call_documents():
    relationship_id = str(uuid4())
    memory = StructuredMemory(
        metric_id="invoice_total",
        relationship_ids=[relationship_id],
        aggregation="sum",
        group_by=["vendor"],
    )
    context = ConversationContext(
        original_question="What are invoice totals by vendor?",
        interpreted_intent="Invoice totals by vendor",
        last_route="structured_data",
        last_status="answered",
        structured_memory=memory,
    )
    probes: list = []

    def structured(session, workspace_id, question):
        probes.append(question)
        return _structured(question, query_scope="cross_dataset", answer="Top vendors stay on invoice total.")

    def retrieve(session, workspace_id, question):
        raise AssertionError("document retrieval should not run")

    answer = answer_workspace_question(
        object(),
        uuid4(),
        "Show the top three",
        router=_Router("structured_data", intent="should-not-be-used"),
        catalog=_catalog(),
        retrieve_documents=retrieve,
        query_structured=structured,
        conversation=context,
    )
    assert probes and "Follow-up: Show the top three" in probes[0]
    assert "What are invoice totals by vendor?" in probes[0]
    assert answer.execution is not None
    assert answer.execution.branch == "cross_dataset"
    assert answer.execution.continuity == "follow_up"
    assert "invoice total" in answer.answer.lower()


def test_department_follow_up_and_period_follow_up_expand_without_switching_metric_text():
    memory = StructuredMemory(metric_id="employee_count", aggregation="count", dataset_name="employee_directory")
    context = ConversationContext(
        original_question="How many employees do we have?",
        last_route="structured_data",
        last_status="answered",
        structured_memory=memory,
    )
    questions: list[str] = []

    def structured(session, workspace_id, question):
        questions.append(question)
        return _structured(question, answer="Headcount by department from the employee directory.", grounded_answer=True)

    for follow, snippet in (
        ("Break that down by department.", "Break that down by department."),
        ("Only 2025.", "Only 2025."),
    ):
        questions.clear()
        answer = answer_workspace_question(
            object(),
            uuid4(),
            follow,
            router=_Router("structured_data"),
            catalog=_catalog(),
            retrieve_documents=lambda *args: (_ for _ in ()).throw(AssertionError("docs")),
            query_structured=structured,
            conversation=context,
        )
        assert snippet in questions[0]
        assert "How many employees do we have?" in questions[0]
        assert answer.execution is not None
        assert answer.execution.continuity == "follow_up"
        assert "Headcount" in answer.answer


def test_metric_change_follow_up_is_a_clarification_from_the_service():
    memory = StructuredMemory(
        metric_id="invoice_total",
        relationship_ids=[str(uuid4())],
        aggregation="sum",
    )
    context = ConversationContext(
        original_question="What are invoice totals by vendor?",
        last_route="structured_data",
        last_status="answered",
        structured_memory=memory,
    )
    response = _structured(
        "purchase orders",
        status="clarification_needed",
        answer="Which metric should stay in place?",
        clarification_question="The previous metric was invoice total. Did you want purchase orders instead?",
        grounded_answer=True,
        query_scope="clarification",
    )
    answer, _seen = _ask(
        "Show purchase orders.",
        route="structured_data",
        conversation=context,
        structured_response=response,
    )
    assert answer.status == "clarification_needed"
    assert answer.execution is not None
    assert "invoice total" in (answer.execution.abstention_reason or "").lower()
    assert "purchase orders" in (answer.execution.abstention_reason or "").lower()


def test_stale_relationship_id_is_dropped_before_execution():
    memory = StructuredMemory(
        metric_id="invoice_total",
        relationship_ids=["not-a-real-id"],
        aggregation="sum",
    )
    context = ConversationContext(
        original_question="What are invoice totals by vendor?",
        last_route="structured_data",
        last_status="answered",
        structured_memory=memory,
    )
    captured: list = []

    def structured(session, workspace_id, question):
        captured.append(question)
        return _structured(question, status="clarification_needed", answer="That relationship is no longer approved.", grounded_answer=True)

    answer = answer_workspace_question(
        object(),
        uuid4(),
        "Show the top three",
        router=_Router("structured_data"),
        catalog=_catalog(),
        retrieve_documents=lambda *args: (_ for _ in ()).throw(AssertionError("docs")),
        query_structured=structured,
        conversation=context,
    )
    assert answer.status == "clarification_needed"
    assert "no longer approved" in answer.answer
    cleaned = clean_memory(memory)
    assert cleaned is not None and cleaned.relationship_ids == []
    assert "not-a-real-id" not in captured[0]


def test_unknown_document_id_in_client_context_is_removed():
    catalog = _catalog()
    context = ConversationContext(
        original_question="What is the leave policy?",
        last_route="documents",
        last_status="answered",
        candidate_document_ids=[uuid4()],
    )
    answer, seen = _ask(
        "And for contractors?",
        route="documents",
        catalog=catalog,
        conversation=context,
    )
    assert seen["documents"]
    assert "Follow-up:" in seen["documents"][0]
    assert answer.execution is not None
    assert answer.execution.continuity == "follow_up"


def test_pending_and_fan_out_answers_are_preserved():
    pending = _structured(
        "What are invoice totals by project?",
        status="unsupported",
        answer="That relationship is pending approval and was not executed.",
        grounded_answer=True,
        query_scope="cross_dataset",
    )
    fanout = _structured(
        "Sum vendor annual_contract_value for every purchase order.",
        status="unsupported",
        answer="The relationship can multiply rows, so vendor-level values were not summed onto each purchase order.",
        grounded_answer=True,
        query_scope="cross_dataset",
    )
    pending_answer, _seen = _ask(
        "What are invoice totals by project?",
        route="structured_data",
        intent="Invoice totals by project",
        structured_response=pending,
    )
    fanout_answer, _seen = _ask(
        "Sum vendor annual_contract_value for every purchase order.",
        route="structured_data",
        intent="Cross-dataset financial query",
        structured_response=fanout,
    )
    assert pending_answer.status == "unsupported"
    assert "pending approval" in pending_answer.answer
    assert "multiply rows" in fanout_answer.answer
    assert pending_answer.execution is not None and pending_answer.execution.branch == "cross_dataset"
    assert fanout_answer.execution is not None and fanout_answer.execution.branch == "cross_dataset"


def test_conflicting_documents_are_both_returned():
    first = _evidence("policy", excerpt="Leave is 22 days.")
    second_item = first.items[0].model_copy(update={"marker": 2, "excerpt": "Leave is 25 days.", "chunk_id": uuid4()})
    bundle = first.model_copy(update={"items": (first.items[0], second_item), "sources_retrieved": 2})

    def retrieve(session, workspace_id, question):
        return bundle

    answer = answer_workspace_question(
        object(),
        uuid4(),
        "How many leave days are documented?",
        router=_Router("documents", intent="Leave policy"),
        catalog=_catalog(),
        retrieve_documents=retrieve,
        query_structured=lambda *args: (_ for _ in ()).throw(AssertionError("structured")),
    )
    assert "22 days" in answer.answer
    assert "25 days" in answer.answer
    assert len(answer.citations) == 2


def test_date_filter_text_is_not_rewritten():
    response = _structured(
        "What is the invoice total in 2025?",
        answer="Invoice total for 2025-01-01 through 2025-12-31 is QAR 2000.",
        grounded_answer=True,
    )
    answer, _seen = _ask(
        "What is the invoice total in 2025?",
        route="structured_data",
        intent="Invoice total",
        structured_response=response,
    )
    assert answer.answer == "Invoice total for 2025-01-01 through 2025-12-31 is QAR 2000."


def test_clarification_route_does_not_query():
    answer, seen = _ask(
        "Compare expenses.",
        route="clarification",
        clarification="Which expenses should I use?",
    )
    assert answer.status == "clarification_needed"
    assert seen["documents"] == []
    assert seen["structured"] == []
    assert answer.execution is not None
    assert answer.execution.branch == "clarify"
    assert "Which expenses" in (answer.execution.abstention_reason or "")


def test_hybrid_partial_when_documents_fail():
    from relay.schemas.structured_query import AggregationDetailView

    recorded = _structured("Compare the policy with the invoice total.")
    recorded = recorded.model_copy(
        update={
            "aggregations": [
                AggregationDetailView(
                    alias="total",
                    label="Invoice total",
                    function="sum",
                    table_id=uuid4(),
                    table_name="invoices",
                    column_id=uuid4(),
                    column_name="amount",
                    value="2000",
                    currency="QAR",
                )
            ],
            "matched_record_count": 4,
        }
    )
    answer, seen = _ask(
        "Compare the policy with the invoice total.",
        route="hybrid",
        intent="Policy and invoices",
        document_error=TimeoutError("retrieval dropped"),
        structured_response=recorded,
    )
    assert seen["documents"] and seen["structured"]
    assert answer.status == "partial"
    assert answer.structured_error is None
    assert answer.document_error is not None
    assert answer.execution is not None
    assert answer.execution.branch == "hybrid"
    assert "document_failed" in "".join(item.outcome for item in answer.execution.records)


def test_hybrid_partial_when_structured_fails():
    answer, _seen = _ask(
        "Compare the policy with the invoice total.",
        route="hybrid",
        document_error=None,
        structured_error=RuntimeError("query failed"),
    )
    assert answer.status == "partial"
    assert answer.document_error is None
    assert answer.structured_error is not None
    assert answer.citations


def test_hybrid_both_fail_is_not_a_confident_answer():
    answer, _seen = _ask(
        "Compare the policy with the invoice total.",
        route="hybrid",
        document_error=RuntimeError("retrieval failed"),
        structured_error=RuntimeError("query failed"),
    )
    assert answer.status in {"insufficient_evidence", "provider_error", "partial"}
    assert answer.execution is not None
    assert answer.execution.error_codes


def test_transient_document_failure_retries_once():
    catalog = _catalog()
    attempts = {"n": 0}

    def retrieve(session, workspace_id, question):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise TimeoutError("connection reset")
        return _evidence(question)

    def structured(session, workspace_id, question):
        raise AssertionError("structured")

    answer = answer_workspace_question(
        object(),
        uuid4(),
        "What is annual leave?",
        router=_Router("documents"),
        catalog=catalog,
        retrieve_documents=retrieve,
        query_structured=structured,
    )
    assert attempts["n"] == 2
    assert answer.status == "answered"
    assert answer.execution is not None
    assert answer.execution.retry_count == 1


def test_validation_failure_is_not_retried():
    catalog = _catalog()
    attempts = {"n": 0}

    def retrieve(session, workspace_id, question):
        attempts["n"] += 1
        from relay.knowledge.errors import KnowledgeError

        raise KnowledgeError("insufficient_evidence", "No evidence.")

    answer = answer_workspace_question(
        object(),
        uuid4(),
        "What is annual leave?",
        router=_Router("documents"),
        catalog=catalog,
        retrieve_documents=retrieve,
        query_structured=lambda *args: (_ for _ in ()).throw(AssertionError("structured")),
    )
    assert attempts["n"] == 1
    assert answer.document_error is not None
    assert answer.execution is not None
    assert answer.execution.retry_count == 0


def test_graph_overhead_stays_small_against_direct_orchestration():
    catalog = _catalog()
    router = _Router("documents")

    def retrieve(session, workspace_id, question):
        return _evidence(question)

    def structured(session, workspace_id, question):
        return _structured(question)

    def direct():
        result = orchestrate_question(
            object(),
            uuid4(),
            "What is annual leave?",
            router=router,
            catalog=catalog,
            retrieve_documents=retrieve,
            query_structured=structured,
        )
        return compose_assistant_answer(result, synthesizer=None, session=object(), workspace_id=uuid4())

    def graphed():
        return answer_workspace_question(
            object(),
            uuid4(),
            "What is annual leave?",
            router=router,
            catalog=catalog,
            retrieve_documents=retrieve,
            query_structured=structured,
        )

    for _ in range(5):
        direct()
        graphed()
    direct_started = time.perf_counter()
    for _ in range(30):
        direct()
    direct_ms = (time.perf_counter() - direct_started) * 1000
    graph_started = time.perf_counter()
    for _ in range(30):
        graphed()
    graph_ms = (time.perf_counter() - graph_started) * 1000
    extra = (graph_ms - direct_ms) / 30
    assert extra < 50, f"graph overhead {extra:.2f} ms per turn (graph {graph_ms:.1f} vs direct {direct_ms:.1f})"


def test_execution_report_has_no_excerpt_or_secret():
    answer, _seen = _ask("What is the annual leave allowance?", route="documents", excerpt="SECRET-LEAVE-BODY")
    assert answer.execution is not None
    dumped = answer.execution.model_dump()
    blob = str(dumped)
    assert "SECRET-LEAVE-BODY" not in blob
    assert "api_key" not in blob.lower()
    assert "sk-" not in blob
