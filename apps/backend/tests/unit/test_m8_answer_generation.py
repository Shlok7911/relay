"""Model answers stay short, cited, and grounded across assistant routes."""

import json
import re
from types import SimpleNamespace
from uuid import uuid4

from relay.assistant.presentation import shape_generated_answer
from relay.assistant.schemas import (
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    EvidencePack,
    OrchestrationResult,
    RoutingDecision,
    SynthesisDraft,
)
from relay.assistant.synthesis import OpenAIHybridSynthesizer, compose_assistant_answer
from relay.core.config import Settings
from relay.schemas.structured_query import (
    AggregationDetailView,
    DatasetSourceRefView,
    ExecutionMetadataView,
    StructuredQueryResponse,
)
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.llm import OpenAIStructuredAnswerExplainer


def _item(excerpt: str, *, marker: int = 1, filename: str = "leave_and_time_off_policy.md", section: str | None = None) -> DocumentEvidenceItem:
    return DocumentEvidenceItem(
        marker=marker,
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename=filename,
        section=section,
        chunk_index=marker - 1,
        excerpt=excerpt,
        similarity=0.9,
    )


def _documents(question: str, items: tuple[DocumentEvidenceItem, ...]) -> OrchestrationResult:
    return OrchestrationResult(
        question=question,
        routing=RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="Policy"),
        document_evidence=DocumentEvidenceBundle(question=question, items=items),
    )


class _Scripted:
    def __init__(self, draft: SynthesisDraft) -> None:
        self._draft = draft

    def synthesize(self, pack, conflicts):
        return self._draft


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]


LEAVE = (
    "Annual leave is 25 working days per full year, pro-rated. "
    "Sick leave is up to 10 company-paid working days. "
    "Leave requests need manager approval. "
    "Unpaid leave is reviewed case by case. "
    "Leave during probation still accrues unless local law differs. "
    "Leave balances are recorded in the HR portal."
)


def test_ordinary_document_answer_is_a_few_sentences():
    verbose = (
        "## 2. Leave entitlement matrix\n"
        "According to the retrieved documents, annual leave is 25 working days per full year, pro-rated. [1] "
        "Sick leave is up to 10 company-paid working days. [1] "
        "Leave requests need manager approval. [1] "
        "Unpaid leave is reviewed case by case. [1] "
        "Leave during probation still accrues unless local law differs. [1] "
        "Leave balances are recorded in the HR portal. [1] "
        "In summary, annual leave is 25 working days per full year, pro-rated. [1]"
    )
    answer = compose_assistant_answer(
        _documents("What is our leave policy?", (_item(LEAVE, section="2. Leave entitlement matrix"),)),
        synthesizer=_Scripted(
            SynthesisDraft(status="answered", answer=verbose, used_document_markers=[1], inferences=[], limitations=[], notes="")
        ),
    )
    assert answer.used_fallback is False
    assert answer.status == "answered"
    assert len(_sentences(answer.answer)) <= 4
    assert "25 working days" in answer.answer
    assert "leave entitlement matrix" not in answer.answer.lower()
    assert "in summary" not in answer.answer.lower()
    assert "according to the retrieved" not in answer.answer.lower()
    assert answer.citations
    assert answer.citations[0].excerpt == LEAVE


def test_repeated_passages_are_not_repeated_in_the_answer():
    fact = "Annual leave is 25 working days per full year, pro-rated."
    answer = compose_assistant_answer(
        _documents("What is annual leave?", (_item(fact), _item(fact, marker=2))),
        synthesizer=_Scripted(
            SynthesisDraft(
                status="answered",
                answer=f"{fact} [1] {fact} [1] {fact} [2]",
                used_document_markers=[1, 2],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    )
    assert answer.answer.lower().count("25 working days") == 1
    assert len(answer.citations) == 1


def test_policy_exceptions_survive_a_shorter_answer():
    answer = compose_assistant_answer(
        _documents("What is our leave policy?", (_item(LEAVE),)),
        synthesizer=_Scripted(
            SynthesisDraft(
                status="answered",
                answer=(
                    "Annual leave is 25 working days per full year, pro-rated. [1] "
                    "Sick leave is up to 10 company-paid working days. [1] "
                    "Leave requests need manager approval. [1] "
                    "Unpaid leave is reviewed case by case. [1] "
                    "Leave balances are recorded in the HR portal. [1] "
                    "Leave during probation still accrues unless local law differs. [1]"
                ),
                used_document_markers=[1],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    )
    assert "unless local law differs" in answer.answer
    assert "pro-rated" in answer.answer
    assert "HR portal" not in answer.answer


def test_structured_answer_states_the_figure_without_internal_ids():
    source = DatasetSourceRefView(
        dataset_id=uuid4(),
        dataset_name="Expenses",
        version_id=uuid4(),
        version_number=3,
        table_id=uuid4(),
        table_name="expenses",
        filename="expenses.xlsx",
    )
    answer = compose_assistant_answer(
        OrchestrationResult(
            question="What were operating expenses in 2024?",
            routing=RoutingDecision(
                route="structured_data",
                required_capabilities=("structured_data",),
                interpreted_intent="operating expenses",
            ),
            structured_result=StructuredQueryResponse(
                status="answered",
                question="What were operating expenses in 2024?",
                interpreted_intent="operating expenses",
                answer="ignored",
                datasets_used=[source],
                applied_filters=["year = 2024", "currency = QAR"],
                aggregations=[
                    AggregationDetailView(
                        alias="total_amount",
                        label="operating expenses",
                        function="sum",
                        table_id=source.table_id,
                        table_name="expenses",
                        column_id=uuid4(),
                        column_name="amount",
                        value=1800,
                        currency="QAR",
                    )
                ],
                rows=[{"total_amount": 1800, "currency_code": "QAR"}],
                row_count=1,
                matched_record_count=12,
                execution=ExecutionMetadataView(duration_ms=2, statement_timeout_ms=8000, row_limit=50),
            ),
        )
    )
    assert "1,800.00" in answer.answer
    assert "QAR" in answer.answer
    assert "2024" in answer.answer
    assert str(source.dataset_id) not in answer.answer
    assert answer.citations == ()
    assert answer.structured_sources[0].dataset_name == "Expenses"
    assert answer.structured_sources[0].version_number == 3
    assert len(_sentences(answer.answer)) <= 3


def test_cross_dataset_answer_leads_with_the_result_and_keeps_provenance():
    expenses = DatasetSourceRefView(
        dataset_id=uuid4(),
        dataset_name="Expenses",
        version_id=uuid4(),
        version_number=2,
        table_id=uuid4(),
        table_name="expenses",
        filename="expenses.xlsx",
    )
    vendors = DatasetSourceRefView(
        dataset_id=uuid4(),
        dataset_name="Vendors",
        version_id=uuid4(),
        version_number=5,
        table_id=uuid4(),
        table_name="vendors",
        filename="vendors.xlsx",
    )
    fact = "Engineering expenditure is QAR 2000."
    answer = compose_assistant_answer(
        OrchestrationResult(
            question="What did engineering spend?",
            routing=RoutingDecision(
                route="hybrid",
                required_capabilities=("documents", "structured_data"),
                interpreted_intent="Engineering expenditure",
            ),
            document_evidence=DocumentEvidenceBundle(
                question="What did engineering spend?",
                items=(_item(fact, filename="budget_note.md"),),
            ),
            structured_result=StructuredQueryResponse(
                status="answered",
                question="What did engineering spend?",
                interpreted_intent="Engineering expenditure",
                answer="ignored",
                datasets_used=[expenses, vendors],
                aggregations=[
                    AggregationDetailView(
                        alias="total_amount",
                        label="Engineering expenditure",
                        function="sum",
                        table_id=expenses.table_id,
                        table_name="expenses",
                        column_id=uuid4(),
                        column_name="amount",
                        value=2000,
                        currency="QAR",
                    )
                ],
                rows=[{"department": "Engineering", "total_amount": 2000}],
                row_count=1,
                matched_record_count=4,
                query_scope="cross_dataset",
                continuity=StructuredMemory(
                    metric_id="transaction_expenditure",
                    relationship_ids=["rel-expenses-vendors"],
                    join_summary="expenses.vendor_id -> vendors.vendor_id",
                    source_grain="expenses.amount",
                ),
                execution=ExecutionMetadataView(
                    duration_ms=3,
                    statement_timeout_ms=8000,
                    row_limit=50,
                    relationship_ids=["rel-expenses-vendors"],
                    join_path=["expenses.vendor_id -> vendors.vendor_id"],
                ),
            ),
        ),
        synthesizer=_Scripted(
            SynthesisDraft(
                status="answered",
                answer=(
                    f"{fact} [1] "
                    "The approved path is expenses.vendor_id -> vendors.vendor_id. "
                    f"In summary, {fact} [1]"
                ),
                used_document_markers=[1],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    )
    assert answer.answer.lower().startswith("engineering expenditure")
    assert "->" not in answer.answer
    assert answer.answer.lower().count("qar 2000") == 1
    assert {item.dataset_name for item in answer.structured_sources} == {"Expenses", "Vendors"}
    assert answer.structured_evidence is not None
    assert answer.structured_evidence.continuity is not None
    assert answer.structured_evidence.continuity.join_summary == "expenses.vendor_id -> vendors.vendor_id"
    assert answer.citations[0].filename == "budget_note.md"


def test_citations_are_limited_to_passages_that_support_the_claim():
    leave = "Annual leave is 25 working days per full year, pro-rated."
    snacks = "The office provides snacks every Friday afternoon for staff."
    answer = compose_assistant_answer(
        _documents(
            "What is annual leave?",
            (_item(leave), _item(snacks, marker=2, filename="office_notes.md")),
        ),
        synthesizer=_Scripted(
            SynthesisDraft(
                status="answered",
                answer=f"{leave} [1] [2]",
                used_document_markers=[1, 2],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    )
    assert "25 working days" in answer.answer
    assert [item.filename for item in answer.citations] == ["leave_and_time_off_policy.md"]


def test_insufficient_evidence_does_not_guess():
    answer = compose_assistant_answer(
        _documents(
            "What is the notice period?",
            (_item("Employees must treat colleagues with respect.", filename="conduct.md"),),
        ),
        synthesizer=_Scripted(
            SynthesisDraft(
                status="insufficient_evidence",
                answer="The notice period is 90 days [1].",
                used_document_markers=[1],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    )
    assert answer.status == "insufficient_evidence"
    assert "90" not in answer.answer
    assert "do not establish" in answer.answer.lower()
    assert answer.citations == ()


def test_a_detailed_request_keeps_the_longer_explanation():
    detailed = (
        "Annual leave is 25 working days per full year, pro-rated. [1] "
        "Sick leave is up to 10 company-paid working days. [1] "
        "Leave requests need manager approval. [1] "
        "Unpaid leave is reviewed case by case. [1] "
        "Leave during probation still accrues unless local law differs. [1] "
        "Leave balances are recorded in the HR portal. [1]"
    )
    answer = compose_assistant_answer(
        _documents("Explain the leave policy in detail", (_item(LEAVE),)),
        synthesizer=_Scripted(
            SynthesisDraft(status="answered", answer=detailed, used_document_markers=[1], inferences=[], limitations=[], notes="")
        ),
    )
    assert "HR portal" in answer.answer
    assert "unless local law differs" in answer.answer
    assert len(_sentences(answer.answer)) >= 6
    assert shape_generated_answer("Explain the leave policy in detail", "One. Two. Three. Four. Five. Six.") .count(".") == 6


def test_existing_routes_still_answer():
    clarification = compose_assistant_answer(
        OrchestrationResult(
            question="Which dataset?",
            routing=RoutingDecision(
                route="clarification",
                required_capabilities=(),
                clarification_question="Which expense dataset should I use?",
                interpreted_intent="Expense total",
            ),
        )
    )
    assert clarification.status == "clarification_needed"
    assert "Which expense dataset" in clarification.answer

    unsupported = compose_assistant_answer(
        OrchestrationResult(
            question="What is the weather?",
            routing=RoutingDecision(
                route="unsupported",
                required_capabilities=(),
                reasoning_summary="That question is outside the available catalogs.",
            ),
        )
    )
    assert unsupported.status == "unsupported"

    documents = compose_assistant_answer(
        _documents("What is annual leave?", (_item("Annual leave is 25 working days per full year, pro-rated."),))
    )
    assert documents.route == "documents"
    assert documents.used_fallback is True
    assert "25 working days" in documents.answer

    source = DatasetSourceRefView(
        dataset_id=uuid4(),
        dataset_name="Expenses",
        version_id=uuid4(),
        version_number=1,
        table_id=uuid4(),
        table_name="expenses",
        filename="expenses.xlsx",
    )
    structured = compose_assistant_answer(
        OrchestrationResult(
            question="What were operating expenses?",
            routing=RoutingDecision(route="structured_data", required_capabilities=("structured_data",)),
            structured_result=StructuredQueryResponse(
                status="answered",
                question="What were operating expenses?",
                interpreted_intent="operating expenses",
                answer="ignored",
                datasets_used=[source],
                aggregations=[
                    AggregationDetailView(
                        alias="total_amount",
                        label="operating expenses",
                        function="sum",
                        table_id=source.table_id,
                        table_name="expenses",
                        column_id=uuid4(),
                        column_name="amount",
                        value=50,
                        currency="QAR",
                    )
                ],
                rows=[{"total_amount": 50, "currency_code": "QAR"}],
                row_count=1,
                matched_record_count=1,
                execution=ExecutionMetadataView(duration_ms=1, statement_timeout_ms=8000, row_limit=50),
            ),
        )
    )
    assert structured.route == "structured_data"
    assert "50.00" in structured.answer


class _FakeCompletions:
    def __init__(self, payload: dict) -> None:
        self.calls: list[dict] = []
        self._payload = payload

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(content=json.dumps(self._payload), refusal=None),
                )
            ]
        )


class _FakeClient:
    def __init__(self, payload: dict) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions(payload))


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        openai_api_key="sk-test",
        openrouter_api_key="sk-or-test",
        rag_llm_provider="openrouter",
        rag_llm_model="configured/model",
        llm_max_retries=0,
    )


def test_generation_prompts_require_a_short_grounded_answer():
    pack = EvidencePack(
        question="What is annual leave?",
        route="documents",
        documents=DocumentEvidenceBundle(question="What is annual leave?", items=(_item("Annual leave is 25 working days."),)),
    )
    client = _FakeClient(
        {
            "status": "answered",
            "answer": "Annual leave is 25 working days. [1]",
            "used_document_markers": [1],
            "inferences": [],
            "limitations": [],
            "notes": "",
        }
    )
    OpenAIHybridSynthesizer(_settings(), client=client).synthesize(pack, ())
    system = client.chat.completions.calls[0]["messages"][0]["content"]
    payload = json.loads(client.chat.completions.calls[0]["messages"][1]["content"])
    assert "Answer first" in system
    assert "2 to 4 sentences" in system
    assert "insufficient_evidence" in system
    assert payload["answer_length"] == "concise"
    assert "response_format" in client.chat.completions.calls[0]
    assert client.chat.completions.calls[0]["extra_body"]["provider"]["require_parameters"] is True

    explainer = _FakeClient({"answer": "Operating expenses were QAR 1,800."})
    text = OpenAIStructuredAnswerExplainer(_settings(), client=explainer).explain(
        "What were operating expenses?",
        {"aggregations": [{"value": 1800, "currency": "QAR"}]},
    )
    instructions = explainer.chat.completions.calls[0]["messages"][0]["content"]
    assert "1 to 3 sentences" in instructions
    assert "QAR 1,800" in text
    assert "join path" in instructions.lower()
