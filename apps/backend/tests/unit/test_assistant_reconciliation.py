"""Stage 3 evidence normalization, conflicts, synthesis, and fallback with fakes."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from relay.assistant.conflicts import classify_conflicts
from relay.assistant.errors import AssistantError
from relay.assistant.evidence import normalize_structured_evidence, pack_orchestration_evidence
from relay.assistant.plan import validate_routing_decision
from relay.assistant.schemas import (
    CapabilityFailure,
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    DocumentKnowledgeRef,
    OrchestrationResult,
    RoutingCatalog,
    RoutingDecision,
    RoutingDraft,
    StructuredDatasetRef,
    SynthesisDraft,
)
from relay.assistant.synthesis import (
    OpenAIHybridSynthesizer,
    compose_assistant_answer,
    deterministic_fallback,
)
from relay.assistant.validate import confirm_answer_citations, dump_synthesis_payload, validate_synthesis
from relay.core.config import Settings
from relay.schemas.structured_query import (
    AggregationDetailView,
    ColumnRefView,
    DatasetSourceRefView,
    ExecutionMetadataView,
    StructuredQueryResponse,
)


class _ScriptedSynthesizer:
    def __init__(self, draft: SynthesisDraft | Exception) -> None:
        self.draft = draft
        self.calls = 0

    def synthesize(self, pack, conflicts):
        self.calls += 1
        if isinstance(self.draft, Exception):
            raise self.draft
        return self.draft


class _FakeCompletions:
    def __init__(self, outcomes: list) -> None:
        self.calls: list[dict] = []
        self._outcomes = list(outcomes)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class _FakeClient:
    def __init__(self, outcomes: list) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions(outcomes))


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        openai_api_key="sk-test",
        openrouter_api_key="sk-or-test",
        rag_llm_provider="openrouter",
        rag_llm_model="configured/model",
        llm_max_retries=0,
    )


def _doc_item(**overrides) -> DocumentEvidenceItem:
    payload = {
        "marker": 1,
        "document_id": uuid4(),
        "chunk_id": uuid4(),
        "filename": "policy.md",
        "chunk_index": 0,
        "excerpt": "Employees receive 22 days of annual leave.",
        "similarity": 0.9,
        "page": 1,
        "section": "Leave",
        "version": "2024.1",
        "effective_date": "2024-01-01",
    }
    payload.update(overrides)
    return DocumentEvidenceItem.model_validate(payload)


def _documents(*items: DocumentEvidenceItem, question: str = "question") -> DocumentEvidenceBundle:
    return DocumentEvidenceBundle(question=question, items=items, sources_retrieved=len(items), threshold=0.25)


def _source(**overrides) -> DatasetSourceRefView:
    payload = {
        "dataset_id": uuid4(),
        "dataset_name": "Expenses",
        "version_id": uuid4(),
        "version_number": 3,
        "table_id": uuid4(),
        "table_name": "expenses",
        "filename": "expenses.xlsx",
    }
    payload.update(overrides)
    return DatasetSourceRefView.model_validate(payload)


def _aggregation(**overrides) -> AggregationDetailView:
    payload = {
        "alias": "total_spend",
        "label": "Total spend",
        "function": "sum",
        "table_id": uuid4(),
        "table_name": "expenses",
        "column_id": uuid4(),
        "column_name": "amount",
        "value": 2000,
        "currency": "QAR",
        "excluded_count": 2,
    }
    payload.update(overrides)
    return AggregationDetailView.model_validate(payload)


def _structured(question: str = "question", **overrides) -> StructuredQueryResponse:
    source = overrides.pop("source", None) or _source()
    column = ColumnRefView(
        table_id=source.table_id,
        table_name=source.table_name,
        column_id=overrides.pop("column_id", uuid4()),
        source_name="amount",
        semantic_role="amount",
        inferred_type="number",
        validation_status="valid",
    )
    payload = {
        "status": "answered",
        "question": question,
        "interpreted_intent": "Sum expenses",
        "answer": "ignored llm explanation",
        "datasets_used": [source],
        "columns_used": [column],
        "applied_filters": ["department = Engineering"],
        "aggregations": [_aggregation(table_id=source.table_id)],
        "rows": [{"department": "Engineering", "total_spend": 2000, "currency": "QAR"}],
        "row_count": 1,
        "matched_record_count": 4,
        "warnings": ["Two formula cells were skipped."],
        "execution": ExecutionMetadataView(duration_ms=5, statement_timeout_ms=8000, row_limit=50),
    }
    payload.update(overrides)
    return StructuredQueryResponse.model_validate(payload)


def _routing(route: str = "hybrid", **overrides) -> RoutingDecision:
    payload = {
        "route": route,
        "interpreted_intent": "Compare policy and spend",
        "required_capabilities": ("documents", "structured_data") if route == "hybrid" else (route,) if route in {"documents", "structured_data"} else (),
        "reasoning_summary": route,
    }
    payload.update(overrides)
    return RoutingDecision.model_validate(payload)


def _result(**overrides) -> OrchestrationResult:
    payload = {
        "question": "Compare the reimbursement policy with engineering spend",
        "routing": _routing(),
        "document_evidence": _documents(_doc_item()),
        "structured_result": _structured(),
        "executed_in_parallel": True,
        "duration_ms": 12,
    }
    payload.update(overrides)
    return OrchestrationResult.model_validate(payload)


def test_document_evidence_normalization_keeps_citation_and_version_metadata():
    item = _doc_item()
    pack = pack_orchestration_evidence(_result(document_evidence=_documents(item)))
    kept = pack.documents.items[0]
    assert kept.document_id == item.document_id
    assert kept.chunk_id == item.chunk_id
    assert kept.marker == 1
    assert kept.filename == "policy.md"
    assert kept.page == 1
    assert kept.section == "Leave"
    assert kept.excerpt == item.excerpt
    assert kept.similarity == pytest.approx(0.9)
    assert kept.version == "2024.1"
    assert kept.effective_date == "2024-01-01"


def test_structured_evidence_normalization_preserves_provenance_and_does_not_flatten():
    source = _source(dataset_name="FY24 Expenses", version_number=7)
    column_id = uuid4()
    response = _structured(
        source=source,
        column_id=column_id,
        applied_filters=["currency = QAR", "quarter = 1"],
        aggregations=[_aggregation(table_id=source.table_id, value=3500.5, currency="QAR", excluded_count=3)],
        matched_record_count=12,
        exclusions={"total_excluded": 3, "formula_cells": 3},
    )
    bundle = normalize_structured_evidence(response)
    assert bundle.sources[0].dataset_id == source.dataset_id
    assert bundle.sources[0].dataset_name == "FY24 Expenses"
    assert bundle.sources[0].version_id == source.version_id
    assert bundle.sources[0].version_number == 7
    assert bundle.sources[0].table_id == source.table_id
    assert column_id in bundle.column_ids
    assert bundle.aggregations[0].value == 3500.5
    assert bundle.aggregations[0].currency == "QAR"
    assert bundle.applied_filters == ("currency = QAR", "quarter = 1")
    assert bundle.matched_record_count == 12
    assert bundle.excluded_record_count == 3
    assert bundle.rows[0]["total_spend"] == 2000
    assert "ignored llm explanation" not in json.dumps(dump_synthesis_payload(pack_orchestration_evidence(_result(structured_result=response)), ()))


def test_verified_agreement():
    document = _doc_item(
        excerpt="The annual IT budget is QAR 1200000 for 2024.",
        filename="budget-policy.md",
    )
    source = _source(dataset_name="IT Budget")
    structured = _structured(
        question="What is the annual IT budget for 2024?",
        source=source,
        applied_filters=["year = 2024"],
        aggregations=[_aggregation(table_id=source.table_id, label="IT budget", value=1200000, currency="QAR")],
        rows=[{"it_budget": 1200000, "currency": "QAR"}],
    )
    pack = pack_orchestration_evidence(
        _result(
            question="What is the annual IT budget for 2024?",
            document_evidence=_documents(document, question="What is the annual IT budget for 2024?"),
            structured_result=structured,
        )
    )
    kinds = {item.classification for item in classify_conflicts(pack)}
    assert "verified_agreement" in kinds
    assert "genuine_contradiction" not in kinds


def test_apparent_discrepancy_budget_versus_quarterly_expenditure():
    document = _doc_item(excerpt="The annual IT budget is QAR 1200000.")
    source = _source(dataset_name="IT Expenses")
    structured = _structured(
        question="What was quarterly IT expenditure in Q1?",
        source=source,
        applied_filters=["quarter = 1"],
        aggregations=[_aggregation(table_id=source.table_id, label="IT expenditure", value=300000, currency="QAR")],
    )
    pack = pack_orchestration_evidence(
        _result(
            question="Compare the annual IT budget with Q1 expenditure",
            document_evidence=_documents(document),
            structured_result=structured,
        )
    )
    conflicts = classify_conflicts(pack)
    assert any(item.classification == "apparent_discrepancy" for item in conflicts)
    assert all(item.classification != "genuine_contradiction" for item in conflicts)


def test_different_currencies_are_never_equivalent():
    document = _doc_item(excerpt="Engineering spent QAR 2000 in Q1 2024.")
    source = _source()
    structured = _structured(
        question="Engineering spend Q1 2024",
        source=source,
        applied_filters=["quarter = 1", "year = 2024"],
        aggregations=[_aggregation(table_id=source.table_id, value=2000, currency="USD")],
    )
    pack = pack_orchestration_evidence(
        _result(
            question="How much did engineering spend in Q1 2024?",
            document_evidence=_documents(document),
            structured_result=structured,
        )
    )
    conflicts = classify_conflicts(pack)
    assert any(item.classification == "apparent_discrepancy" for item in conflicts)
    assert all(item.classification != "genuine_contradiction" for item in conflicts)


def test_different_reporting_periods_are_not_contradictions():
    document = _doc_item(excerpt="Engineering spent QAR 8000 in 2024.")
    source = _source()
    structured = _structured(
        question="Engineering spend Q1 2024",
        source=source,
        applied_filters=["quarter = 1", "year = 2024"],
        aggregations=[_aggregation(table_id=source.table_id, value=2000, currency="QAR")],
    )
    pack = pack_orchestration_evidence(
        _result(
            question="How much did engineering spend?",
            document_evidence=_documents(document),
            structured_result=structured,
        )
    )
    conflicts = classify_conflicts(pack)
    assert any(item.classification == "apparent_discrepancy" for item in conflicts)
    assert all(item.classification != "genuine_contradiction" for item in conflicts)


def test_genuine_contradiction_same_metric_currency_and_period():
    document = _doc_item(excerpt="Engineering spent QAR 2000 in Q1 2024.")
    source = _source()
    structured = _structured(
        question="Engineering expenditure Q1 2024",
        source=source,
        applied_filters=["quarter = 1", "year = 2024"],
        aggregations=[_aggregation(table_id=source.table_id, label="Engineering expenditure", value=3500, currency="QAR")],
    )
    pack = pack_orchestration_evidence(
        _result(
            question="How much did engineering spend in Q1 2024?",
            document_evidence=_documents(document),
            structured_result=structured,
        )
    )
    assert any(item.classification == "genuine_contradiction" for item in classify_conflicts(pack))


def test_missing_evidence_does_not_prove_a_policy_absent():
    pack = pack_orchestration_evidence(
        _result(
            document_evidence=_documents(),
            structured_result=_structured(),
        )
    )
    conflicts = classify_conflicts(pack)
    assert any(item.classification == "missing_evidence" for item in conflicts)
    assert any("not evidence that a policy" in item.summary.lower() for item in conflicts)


def test_unresolved_ambiguity_when_sources_are_not_comparable():
    document = _doc_item(excerpt="Employees receive 22 days of annual leave.")
    source = _source(dataset_name="Vendor invoices")
    structured = _structured(
        question="Vendor invoice total",
        source=source,
        aggregations=[_aggregation(table_id=source.table_id, label="Invoice total", value=8800, currency="QAR")],
        rows=[{"invoice_total": 8800}],
    )
    pack = pack_orchestration_evidence(
        _result(
            question="Summarize whatever is on file",
            document_evidence=_documents(document),
            structured_result=structured,
        )
    )
    assert any(item.classification == "unresolved_ambiguity" for item in classify_conflicts(pack))


def test_policy_is_not_a_transaction_and_transactions_are_not_obligations():
    policy = _doc_item(excerpt="The reimbursement policy cap is QAR 500 per claim.")
    contract = _doc_item(marker=2, excerpt="The vendor contract obligation is QAR 50000 annually.", filename="contract.md")
    source = _source()
    spend = _structured(
        question="Reimbursement claim payments",
        source=source,
        aggregations=[_aggregation(table_id=source.table_id, label="Claim payments", value=500, currency="QAR")],
    )
    policy_pack = pack_orchestration_evidence(
        _result(
            question="Reimbursement policy versus claim payments",
            document_evidence=_documents(policy),
            structured_result=spend,
        )
    )
    contract_pack = pack_orchestration_evidence(
        _result(
            question="Contract obligation versus invoice payments",
            document_evidence=_documents(contract),
            structured_result=spend,
        )
    )
    assert any(item.classification == "apparent_discrepancy" for item in classify_conflicts(policy_pack))
    assert any(item.classification == "apparent_discrepancy" for item in classify_conflicts(contract_pack))


def test_citation_validation_keeps_supplied_markers_only():
    pack = pack_orchestration_evidence(_result())
    draft = SynthesisDraft(
        status="answered",
        answer="Employees receive 22 days of annual leave [1]. Expenses version 3 records QAR 2000 for Engineering.",
        used_document_markers=[1],
        inferences=[],
        limitations=[],
        notes="",
    )
    text, citations, dropped = validate_synthesis(draft, pack)
    assert dropped is False
    assert citations[0].marker == 1
    assert citations[0].chunk_id == pack.documents.items[0].chunk_id
    assert "22" in text
    assert "2000" in text


def test_invented_citation_markers_are_rejected():
    pack = pack_orchestration_evidence(_result())
    draft = SynthesisDraft(
        status="answered",
        answer="Employees receive 22 days of annual leave [99].",
        used_document_markers=[99],
        inferences=[],
        limitations=[],
        notes="",
    )
    text, citations, dropped = validate_synthesis(draft, pack)
    assert dropped is True
    assert citations == ()
    assert text == ""


def test_unsupported_synthesis_claims_are_removed():
    pack = pack_orchestration_evidence(_result())
    draft = SynthesisDraft(
        status="answered",
        answer="The CEO salary is QAR 900000 [1].",
        used_document_markers=[1],
        inferences=[],
        limitations=[],
        notes="",
    )
    text, citations, dropped = validate_synthesis(draft, pack)
    assert dropped is True
    assert "900000" not in text
    assert citations == () or "CEO" not in text


def test_hybrid_synthesis_uses_supplied_evidence_and_strict_schema():
    pack = pack_orchestration_evidence(_result())
    payload = {
        "status": "answered",
        "answer": "Employees receive 22 days of annual leave [1]. Expenses version 3 records QAR 2000 for Engineering.",
        "used_document_markers": [1],
        "inferences": [],
        "limitations": [],
        "notes": "",
    }
    client = _FakeClient(
        [
            SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content=json.dumps(payload), refusal=None),
                    )
                ]
            )
        ]
    )
    synthesizer = OpenAIHybridSynthesizer(_settings(), client=client)
    answer = compose_assistant_answer(_result(), synthesizer=synthesizer)
    assert answer.status in {"answered", "partial"}
    assert answer.used_fallback is False
    assert answer.citations[0].filename == "policy.md"
    assert answer.structured_sources[0].version_number == 3
    request = client.chat.completions.calls[0]
    schema = request["response_format"]["json_schema"]
    assert schema["name"] == "relay_assistant_hybrid_answer"
    assert schema["strict"] is True
    user = json.loads(request["messages"][1]["content"])
    assert "query_plan" not in json.dumps(user)
    assert user["structured_results"]["aggregations"][0]["value"] == 2000


def test_one_capability_failure_is_partial_and_keeps_the_other_source():
    result = _result(
        structured_result=None,
        structured_error=CapabilityFailure(
            capability="structured_data",
            code="assistant_unavailable",
            message="The structured query provider timed out.",
        ),
    )
    answer = compose_assistant_answer(
        result,
        synthesizer=_ScriptedSynthesizer(
            SynthesisDraft(
                status="partial",
                answer="Employees receive 22 days of annual leave [1]. Structured records were unavailable.",
                used_document_markers=[1],
                inferences=[],
                limitations=["Structured querying failed."],
                notes="",
            )
        ),
    )
    assert answer.status == "partial"
    assert answer.citations
    assert answer.structured_error is not None
    assert "complete hybrid" not in answer.answer.lower()
    assert "22 days" in answer.answer


def test_insufficient_evidence_when_neither_source_is_useful():
    answer = compose_assistant_answer(
        _result(document_evidence=_documents(), structured_result=_structured(status="no_data", aggregations=[], rows=[], matched_record_count=0, datasets_used=[]))
    )
    assert answer.status == "insufficient_evidence"
    assert answer.used_fallback is True


def test_provider_failure_falls_back_without_discarding_evidence():
    result = _result()
    answer = compose_assistant_answer(
        result,
        synthesizer=_ScriptedSynthesizer(
            AssistantError("assistant_unavailable", "The assistant timed out.", status_code=503)
        ),
    )
    assert answer.used_fallback is True
    assert answer.status == "partial"
    assert "[1]" in answer.answer
    assert answer.citations
    assert answer.citations[0].marker == 1
    assert "version 3" in answer.answer
    assert answer.document_evidence.items
    assert answer.structured_evidence.aggregations[0].value == 2000


def test_invalid_structured_output_uses_deterministic_fallback():
    client = _FakeClient(
        [
            SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content="not-json", refusal=None),
                    )
                ]
            )
        ]
    )
    original = _result()
    answer = compose_assistant_answer(original, synthesizer=OpenAIHybridSynthesizer(_settings(), client=client))
    assert answer.used_fallback is True
    assert "Capabilities executed" not in answer.answer
    assert answer.structured_sources[0].dataset_id == original.structured_result.datasets_used[0].dataset_id
    fallback = deterministic_fallback(pack_orchestration_evidence(original), ())
    assert "Document evidence" in fallback
    assert "Structured sources" in fallback


def test_partial_when_synthesis_drops_all_claims_but_evidence_remains():
    answer = compose_assistant_answer(
        _result(),
        synthesizer=_ScriptedSynthesizer(
            SynthesisDraft(
                status="answered",
                answer="The board approved a merger yesterday [1].",
                used_document_markers=[1],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    )
    assert answer.used_fallback is True
    assert answer.status == "partial"
    assert answer.dropped_claims is True
    assert answer.citations
    assert answer.document_evidence is not None
    assert answer.structured_evidence is not None


def test_confirm_answer_citations_rejects_mutated_excerpts():
    workspace = uuid4()

    class _Chunk:
        def __init__(self, citation):
            self.id = citation.chunk_id
            self.document_id = citation.document_id
            self.workspace_id = workspace
            self.chunk_index = citation.chunk_index
            self.content = "stored excerpt"

    class _Document:
        def __init__(self, citation):
            self.filename = citation.filename
            self.workspace_id = workspace
            self.status = "ready"

    citation = compose_assistant_answer(
        _result(),
        synthesizer=_ScriptedSynthesizer(
            SynthesisDraft(
                status="answered",
                answer="Employees receive 22 days of annual leave [1].",
                used_document_markers=[1],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    ).citations[0]

    class _Session:
        def execute(self, _stmt):
            return SimpleNamespace(all=lambda: [(_Chunk(citation), _Document(citation))])

    assert confirm_answer_citations(_Session(), workspace, (citation,)) == ()


def test_unsupported_route_vs_missing_upload():
    missing = compose_assistant_answer(
        _result(
            routing=_routing(
                route="unsupported",
                required_capabilities=(),
                reasoning_summary="No ready documents are available in this workspace.",
            ),
            document_evidence=None,
            structured_result=None,
        )
    )
    other = compose_assistant_answer(
        _result(
            routing=_routing(
                route="unsupported",
                required_capabilities=(),
                reasoning_summary="That question is outside the available catalogs.",
            ),
            document_evidence=None,
            structured_result=None,
        )
    )
    assert missing.status == "insufficient_evidence"
    assert "have not been uploaded" in missing.answer
    assert other.status == "unsupported"


def test_stage2_routing_still_validates_hybrid_catalogs():
    catalog = RoutingCatalog(
        documents=(
            DocumentKnowledgeRef(
                document_id=uuid4(),
                filename="policy.md",
                status="ready",
                content_type="text/markdown",
                chunk_count=2,
            ),
        ),
        datasets=(StructuredDatasetRef(dataset_id=uuid4(), dataset_name="Expenses", availability="queryable", reason="ready"),),
    )
    decision = validate_routing_decision(
        RoutingDraft.model_validate(
            {
                "route": "hybrid",
                "interpreted_intent": "both",
                "candidate_document_ids": [],
                "candidate_dataset_ids": [],
                "clarification_question": None,
                "clarification_options": [],
                "reasoning_summary": "both",
            }
        ),
        catalog,
    )
    assert decision.route == "hybrid"
