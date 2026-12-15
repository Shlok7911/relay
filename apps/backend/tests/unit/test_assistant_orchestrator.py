"""Orchestration with injected fakes: routes, parallel hybrid, and isolated failures."""

import threading
from uuid import uuid4

from relay.assistant.orchestrator import orchestrate_question
from relay.assistant.plan import validate_routing_decision
from relay.assistant.schemas import (
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    DocumentKnowledgeRef,
    RoutingCatalog,
    RoutingDraft,
    StructuredDatasetRef,
)
from relay.knowledge.errors import KnowledgeError
from relay.schemas.structured_query import ExecutionMetadataView, StructuredQueryResponse
from relay.structured.errors import StructuredError


class _ValidatingRouter:
    def __init__(self, draft: RoutingDraft) -> None:
        self.draft = draft
        self.calls: list[str] = []

    def route(self, question: str, catalog: RoutingCatalog):
        self.calls.append(question)
        return validate_routing_decision(self.draft, catalog)


def _catalog() -> tuple[RoutingCatalog, object, object]:
    doc_id = uuid4()
    dataset_id = uuid4()
    catalog = RoutingCatalog(
        documents=(
            DocumentKnowledgeRef(
                document_id=doc_id,
                filename="policy.md",
                status="ready",
                content_type="text/markdown",
                chunk_count=2,
            ),
        ),
        datasets=(
            StructuredDatasetRef(
                dataset_id=dataset_id,
                dataset_name="Expenses",
                availability="queryable",
                reason="ready",
            ),
        ),
    )
    return catalog, doc_id, dataset_id


def _draft(route: str, **overrides) -> RoutingDraft:
    payload = {
        "route": route,
        "interpreted_intent": "test",
        "candidate_document_ids": [],
        "candidate_dataset_ids": [],
        "clarification_question": None,
        "clarification_options": [],
        "reasoning_summary": route,
    }
    payload.update(overrides)
    return RoutingDraft.model_validate(payload)


def _evidence(question: str) -> DocumentEvidenceBundle:
    return DocumentEvidenceBundle(
        question=question,
        items=(
            DocumentEvidenceItem(
                marker=1,
                document_id=uuid4(),
                chunk_id=uuid4(),
                filename="policy.md",
                chunk_index=0,
                excerpt="Annual leave is 22 days.",
                similarity=0.91,
            ),
        ),
        sources_retrieved=1,
        threshold=0.25,
    )


def _structured(question: str, **overrides) -> StructuredQueryResponse:
    payload = {
        "status": "answered",
        "question": question,
        "answer": "Engineering spent QAR 2,000.",
        "execution": ExecutionMetadataView(duration_ms=5, statement_timeout_ms=8000, row_limit=50),
    }
    payload.update(overrides)
    return StructuredQueryResponse.model_validate(payload)


def test_documents_only_does_not_call_structured():
    catalog, _, _ = _catalog()
    structured_calls: list[str] = []

    def retrieve(session, workspace_id, question):
        return _evidence(question)

    def structured(session, workspace_id, question):
        structured_calls.append(question)
        return _structured(question)

    result = orchestrate_question(
        object(),
        uuid4(),
        "What is our annual leave policy?",
        router=_ValidatingRouter(_draft("documents")),
        catalog=catalog,
        retrieve_documents=retrieve,
        query_structured=structured,
    )
    assert result.routing.route == "documents"
    assert result.document_evidence is not None
    assert result.document_evidence.items[0].excerpt.startswith("Annual leave")
    assert result.structured_result is None
    assert structured_calls == []
    assert result.executed_in_parallel is False


def test_structured_only_does_not_call_documents():
    catalog, _, _ = _catalog()
    document_calls: list[str] = []

    def retrieve(session, workspace_id, question):
        document_calls.append(question)
        return _evidence(question)

    def structured(session, workspace_id, question):
        return _structured(question, status="clarification_needed", clarification_question="Which currency?", answer="Which currency?")

    result = orchestrate_question(
        object(),
        uuid4(),
        "How much did Engineering spend?",
        router=_ValidatingRouter(_draft("structured_data")),
        catalog=catalog,
        retrieve_documents=retrieve,
        query_structured=structured,
    )
    assert result.routing.route == "structured_data"
    assert result.document_evidence is None
    assert result.structured_result is not None
    assert result.structured_result.status == "clarification_needed"
    assert result.structured_result.clarification_question == "Which currency?"
    assert document_calls == []


def test_clarification_and_unsupported_skip_capabilities():
    catalog, _, _ = _catalog()
    calls: list[str] = []

    def boom(session, workspace_id, question):
        calls.append(question)
        raise AssertionError("should not run")

    clarify = orchestrate_question(
        object(),
        uuid4(),
        "What's our total expenditure?",
        router=_ValidatingRouter(
            _draft("clarification", clarification_question="Which currency should I use?", clarification_options=["QAR"])
        ),
        catalog=catalog,
        retrieve_documents=boom,
        query_structured=boom,
    )
    assert clarify.routing.route == "clarification"
    assert calls == []

    unsupported = orchestrate_question(
        object(),
        uuid4(),
        "What is the weather?",
        router=_ValidatingRouter(_draft("unsupported")),
        catalog=catalog,
        retrieve_documents=boom,
        query_structured=boom,
    )
    assert unsupported.routing.route == "unsupported"
    assert calls == []


def test_hybrid_runs_in_parallel_and_keeps_independent_results():
    catalog, _, _ = _catalog()
    started = threading.Event()
    release = threading.Event()
    order: list[str] = []

    def retrieve(session, workspace_id, question):
        order.append("doc-start")
        started.set()
        assert release.wait(2)
        order.append("doc-end")
        return _evidence(question)

    def structured(session, workspace_id, question):
        assert started.wait(2)
        order.append("str-start")
        release.set()
        order.append("str-end")
        return _structured(question)

    result = orchestrate_question(
        object(),
        uuid4(),
        "Are reimbursements compliant with policy?",
        router=_ValidatingRouter(_draft("hybrid")),
        catalog=catalog,
        retrieve_documents=retrieve,
        query_structured=structured,
    )
    assert result.executed_in_parallel is True
    assert result.document_evidence is not None
    assert result.structured_result is not None
    assert "doc-start" in order and "str-start" in order
    assert order.index("str-start") < order.index("doc-end")


def test_one_source_failure_preserves_the_other():
    catalog, _, _ = _catalog()

    def retrieve(session, workspace_id, question):
        raise KnowledgeError("embedding_unavailable", "The embedding provider is unavailable.")

    def structured(session, workspace_id, question):
        return _structured(question)

    result = orchestrate_question(
        object(),
        uuid4(),
        "Travel spend versus policy",
        router=_ValidatingRouter(_draft("hybrid")),
        catalog=catalog,
        retrieve_documents=retrieve,
        query_structured=structured,
        parallel=False,
    )
    assert result.document_error is not None
    assert result.document_error.code == "embedding_unavailable"
    assert result.document_evidence is None
    assert result.structured_result is not None
    assert result.structured_result.status == "answered"


def test_both_sources_fail_independently():
    catalog, _, _ = _catalog()

    def retrieve(session, workspace_id, question):
        raise KnowledgeError("assistant_unavailable", "Documents failed.")

    def structured(session, workspace_id, question):
        raise StructuredError("assistant_unavailable", "Structured failed.", status_code=503)

    result = orchestrate_question(
        object(),
        uuid4(),
        "Vendors and contracts",
        router=_ValidatingRouter(_draft("hybrid")),
        catalog=catalog,
        retrieve_documents=retrieve,
        query_structured=structured,
        parallel=False,
    )
    assert result.document_error is not None
    assert result.structured_error is not None
    assert result.document_evidence is None
    assert result.structured_result is None


def test_structured_no_data_and_unsupported_are_propagated():
    catalog, _, _ = _catalog()

    def retrieve(session, workspace_id, question):
        raise AssertionError("documents should not run")

    def structured(session, workspace_id, question):
        return _structured(question, status="no_data", answer="No queryable structured datasets.")

    result = orchestrate_question(
        object(),
        uuid4(),
        "Sum invoices",
        router=_ValidatingRouter(_draft("structured_data")),
        catalog=catalog,
        retrieve_documents=retrieve,
        query_structured=structured,
    )
    assert result.structured_result.status == "no_data"

    def unsupported(session, workspace_id, question):
        return _structured(question, status="unsupported", answer="That metric is not in the catalog.")

    blocked = orchestrate_question(
        object(),
        uuid4(),
        "Average employee happiness",
        router=_ValidatingRouter(_draft("structured_data")),
        catalog=catalog,
        retrieve_documents=retrieve,
        query_structured=unsupported,
    )
    assert blocked.structured_result.status == "unsupported"
