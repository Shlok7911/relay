"""R3.17 conversational answers, coverage, conflicts, and follow-ups."""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from relay.assistant.context import conversation_context_from_answer, expand_question
from relay.assistant.converse import suggest_questions
from relay.assistant.errors import AssistantError
from relay.assistant.orchestrator import select_route
from relay.assistant.coverage import coverage_gaps, question_aspects, truncated_passages
from relay.assistant.policies import relate_policies
from relay.assistant.schemas import (
    AssistantAnswer,
    CapabilityFailure,
    ConversationContext,
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    EvidencePack,
    OrchestrationResult,
    RoutingCatalog,
    RoutingDecision,
    StructuredEvidenceBundle,
    SynthesisDraft,
)
from relay.schemas.structured_query import ExecutionMetadataView, StructuredQueryResponse
from relay.structured.query.continuity import MemoryFilter
from relay.structured.query.executor import ExclusionCounts, ExecutionResult
from relay.structured.query.intelligence import _ranked, _summary_answer, build_plan
from relay.structured.query.validate import validate_plan
from relay.structured.relationships.questions import interpret_cross_dataset
from relay.assistant.evidence import pack_orchestration_evidence
from relay.assistant.synthesis import compose_assistant_answer
from relay.assistant.validate import validate_synthesis
from relay.structured.evaluation.fixture import northstar_schema
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.explain import explain_quarter_change
from relay.structured.query.intelligence import understand_question

TODAY = date(2026, 12, 14)
APPROVAL = (
    "Who can approve a USD 40,000 commitment, and what procurement requirements apply?"
)


def _follow(question: str, memory: StructuredMemory):
    return understand_question(f"ignored\nFollow-up: {question}", northstar_schema(), today=TODAY, memory=memory)


def test_policy_pairs_stay_consistent_conflict_or_explicitly_superseded():
    same = relate_policies(
        (
            ("financial_management_policy.md", "A department head approves commitments up to USD 2,500."),
            ("employee_expense_reimbursement_policy.md", "A department head approves claims up to USD 2,500."),
        )
    )
    assert same.kind == "consistent"
    assert "same figure" in same.text

    conflict = relate_policies(
        (
            ("financial_management_policy.md", "A line manager approves expenses through USD 2,500."),
            ("employee_expense_reimbursement_policy.md", "A department head approves expenses from USD 501."),
        )
    )
    assert conflict.kind == "conflict"
    assert "financial_management_policy.md" in conflict.text
    assert "employee_expense_reimbursement_policy.md" in conflict.text
    assert "USD 2,500" in conflict.text
    assert "USD 501" in conflict.text
    assert "precedence" in conflict.text
    assert "inconsistent" in conflict.text
    assert "confirm" in conflict.text

    superseded = relate_policies(
        (
            ("financial_management_policy.md", "This financial policy supersedes the reimbursement policy for approvals above USD 2,500."),
            ("employee_expense_reimbursement_policy.md", "A department head approves expenses from USD 501."),
        )
    )
    assert superseded.kind == "supersedes"
    assert "Precedence is stated" in superseded.text
    assert "supersedes" in superseded.text

    missing = relate_policies(
        (
            ("financial_management_policy.md", "Department heads approve up to USD 10,000."),
            ("travel_policy.md", "Travel approvals stop at USD 1,000."),
        )
    )
    assert missing.kind == "conflict"
    assert "do not say which document takes precedence" in missing.text

    records = relate_policies(
        (("financial_management_policy.md", "The approval limit is USD 2,500."),),
        ("USD 40000",),
    )
    assert records.kind == "records"
    assert "does not decide which policy applies" in records.text
    assert "USD 2,500" in records.text
    assert "USD 40000" in records.text


def test_multi_part_questions_do_not_treat_similarity_as_coverage():
    aspects = question_aspects(APPROVAL)
    assert {item.key for item in aspects} == {"approval", "procurement"}
    gaps = coverage_gaps(APPROVAL, ("Priority 1 acknowledgement is within 30 minutes.",))
    assert len(gaps) == 2
    assert any("financial approval authority" in item for item in gaps)
    assert any("procurement requirement" in item for item in gaps)
    assert any("similarity" in item for item in gaps)
    covered = coverage_gaps(
        APPROVAL,
        (
            "The finance controller approves commitments from USD 10,001 to USD 50,000.",
            "Procurement requires three written bids above USD 25,000.",
        ),
    )
    assert covered == ()
    cut = "Procurement for this commitment is described in the following section and then"
    cut = cut + (" more text" * 20)
    markers = truncated_passages(APPROVAL, ((2, cut),))
    assert markers == (2,)


def test_document_answer_states_the_missing_part_instead_of_dumping_excerpts():
    routing = RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="Approval rule")
    evidence = DocumentEvidenceBundle(
        question=APPROVAL,
        items=(
            DocumentEvidenceItem(
                marker=1,
                document_id=uuid4(),
                chunk_id=uuid4(),
                filename="financial_management_policy.md",
                chunk_index=4,
                excerpt="A department head and the finance controller approve commitments from USD 10,001 to USD 50,000.",
                similarity=0.91,
            ),
        ),
        coverage_gaps=(
            "The retrieved passages do not include the procurement requirement. That part is unanswered.",
        ),
    )
    answer = compose_assistant_answer(
        OrchestrationResult(question=APPROVAL, routing=routing, document_evidence=evidence)
    )
    assert answer.status == "partial"
    assert answer.answer.startswith("A department head")
    assert "[1]" not in answer.answer
    assert answer.citations[0].marker == 1
    assert "procurement requirement" in answer.answer
    assert "retrieved passages" not in answer.answer.lower()
    assert "Document evidence:" not in answer.answer
    assert "Capabilities executed" not in answer.answer
    assert any("precedence" in item or "not covered" in item for item in answer.suggested_questions)


def test_quarter_change_uses_executed_rows_and_does_not_invent_a_cause():
    text = explain_quarter_change(
        (
            {"period_quarter": "Q2", "total_amount": "100.00", "currency_code": "USD"},
            {"period_quarter": "Q3", "total_amount": "150.50", "currency_code": "USD"},
        ),
        3,
    )
    assert "50.50" in text
    assert "USD" in text
    assert "does not prove a cause" in text
    mixed = explain_quarter_change(
        (
            {"period_quarter": "Q2", "total_amount": "10", "currency_code": "USD"},
            {"period_quarter": "Q3", "total_amount": "12", "currency_code": "QAR"},
        ),
        3,
    )
    assert "not subtracted" in mixed
    assert "22" not in mixed
    by_period = explain_quarter_change(
        (
            {"period": "2025-Q2", "total_amount": "59208.87", "currency_code": "USD"},
            {"period": "2025-Q3", "total_amount": "51510.49", "currency_code": "USD"},
            {"period": "2025-Q2", "total_amount": "1014223.69", "currency_code": "QAR"},
            {"period": "2025-Q3", "total_amount": "1349797.32", "currency_code": "QAR"},
        ),
        3,
    )
    assert "USD" in by_period and "QAR" in by_period
    assert "lower" in by_period and "higher" in by_period
    assert "not subtracted" in by_period
    assert "does not prove a cause" in by_period
    assert "1863432" not in by_period


def test_comparing_two_quarters_keeps_both_periods():
    found = understand_question(
        "Compare Q3 2025 transaction expenditure with Q2 2025.",
        northstar_schema(),
        today=TODAY,
    )
    assert found.action == "answer"
    assert found.metric_id == "transaction_expenditure"
    assert found.focus_quarter == 3
    assert found.grain == "quarter"
    assert found.period_start == date(2025, 4, 1)
    assert found.period_end == date(2025, 9, 30)


def test_why_question_keeps_the_year_and_does_not_drop_the_comparison_quarter():
    found = understand_question(
        "Why did transaction expenditure increase in Q3 2025?",
        northstar_schema(),
        today=TODAY,
    )
    assert found.action == "answer"
    assert found.metric_id == "transaction_expenditure"
    assert found.focus_quarter == 3
    assert found.period_label == "2025"
    assert found.grain == "quarter"
    assert found.period_start == date(2025, 1, 1)
    assert found.period_end == date(2025, 12, 31)


def test_follow_ups_keep_metric_and_change_only_what_was_asked():
    first = understand_question("What was our transaction expenditure in 2025?", northstar_schema(), today=TODAY)
    assert first.metric_id == "transaction_expenditure"
    assert first.period_label == "2025"
    memory = StructuredMemory(
        metric_id="transaction_expenditure",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        period_label="2025",
        aggregation="sum",
        dataset_name=first.primary.table.dataset_name if first.primary else None,
    )
    department = _follow("Which department spent the most?", memory)
    assert department.action == "answer"
    assert department.metric_id == "transaction_expenditure"
    assert department.period_label == "2025"
    assert "department" in department.group_by
    assert department.extreme == "max"
    why = _follow("Why?", memory)
    assert why.action == "answer"
    assert why.explain is True
    assert why.metric_id == "transaction_expenditure"
    assert why.period_label == "2025"
    compared = _follow("Compare that with 2024.", memory)
    assert compared.action == "answer"
    assert compared.metric_id == "transaction_expenditure"
    assert compared.period_label == "2024"
    same = _follow("those", memory)
    assert same.action == "answer"
    assert same.metric_id == "transaction_expenditure"
    assert same.period_label == "2025"
    ambiguous = _follow("Compare that with the board.", memory)
    assert ambiguous.action == "clarify"
    incompatible = _follow("Add the USD and QAR totals together.", memory)
    assert incompatible.action == "clarify"
    assert "currencies" in (incompatible.message or "").lower()


def test_partial_answer_keeps_structured_memory_for_the_next_turn():
    memory = StructuredMemory(metric_id="transaction_expenditure", period_label="2025", aggregation="sum")
    answer = AssistantAnswer(
        status="partial",
        question="How much did we spend in 2025?",
        answer="The total is incomplete.",
        route="structured_data",
        structured_evidence=StructuredEvidenceBundle(status="answered", continuity=memory),
    )
    context = conversation_context_from_answer(answer, user_question=answer.question)
    assert context.structured_memory is not None
    assert context.structured_memory.metric_id == "transaction_expenditure"
    assert context.structured_memory.period_label == "2025"


def test_asked_amount_does_not_drop_the_threshold_that_contains_it():
    financial = (
        "Financial approval thresholds\n"
        "| 10,001–50,000 | Department head and Finance Controller |\n"
        "Commitments are aggregated over 12 months; splitting is prohibited."
    )
    reimbursement = (
        "4. Approval hierarchy\n"
        "| Above USD 10,000 or unbudgeted commitment | CFO; CEO where delegation requires |\n"
        "No employee may approve their own claim."
    )
    routing = RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="Approval rule")
    evidence = DocumentEvidenceBundle(
        question=APPROVAL,
        items=(
            DocumentEvidenceItem(
                marker=1,
                document_id=uuid4(),
                chunk_id=uuid4(),
                filename="financial_management_policy.md",
                chunk_index=4,
                excerpt=financial,
                similarity=0.84,
            ),
            DocumentEvidenceItem(
                marker=5,
                document_id=uuid4(),
                chunk_id=uuid4(),
                filename="employee_expense_reimbursement_policy.md",
                chunk_index=2,
                excerpt=reimbursement,
                similarity=0.68,
            ),
        ),
    )
    pack = pack_orchestration_evidence(
        OrchestrationResult(question=APPROVAL, routing=routing, document_evidence=evidence)
    )
    draft = SynthesisDraft(
        status="partial",
        answer=(
            "A USD 40,000 commitment falls in the USD 10,001–50,000 band, which requires "
            "Department head and Finance Controller approval [1]. "
            "The employee expense reimbursement policy states a different hierarchy: above USD 10,000 "
            "or an unbudgeted commitment requires CFO, and CEO where delegation requires [5]. "
            "The CEO personally approves every USD 40,000 commitment [1]."
        ),
        used_document_markers=[1, 5],
        inferences=[],
        limitations=[],
        notes="",
    )
    text, citations, dropped = validate_synthesis(draft, pack)
    assert dropped is True
    assert "Department head and Finance Controller" in text
    assert "CFO" in text
    assert "personally approves" not in text
    assert {item.marker for item in citations} == {1, 5}


def _spend_memory(**updates) -> StructuredMemory:
    payload = dict(
        metric_id="transaction_expenditure",
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
        period_label="2024",
        dataset_name="expense_transactions",
        aggregation="sum",
        group_by=["department"],
    )
    payload.update(updates)
    return StructuredMemory(**payload)


def _rows(**overrides) -> ExecutionResult:
    payload = dict(
        rows=({"department": "Operations", "currency_code": "USD", "total_amount": "100.00"},),
        matched_record_count=4,
        total_row_count=1,
        truncated=False,
        duration_ms=1,
        statement_timeout_ms=8000,
        exclusions=ExclusionCounts(),
        warnings=(),
        currencies_observed=("USD",),
    )
    payload.update(overrides)
    return ExecutionResult(**payload)


def test_project_follow_up_keeps_the_selected_interpretation_without_a_join():
    catalog = northstar_schema()
    memory = _spend_memory()
    asked = _follow("What about those projects?", memory)
    assert asked.action == "clarify"
    assert "approved join" in (asked.message or "")
    assert any("by project" in option.lower() for option in asked.options)
    assert any(option == "Show project expenditure" for option in asked.options)
    selected = next(option for option in asked.options if "by project" in option.lower())
    context = ConversationContext(
        original_question="How much did we spend in 2025?",
        interpreted_intent="transaction expenditure",
        pending_clarification=asked.message,
        pending_options=asked.options,
        structured_memory=memory,
    )
    expanded = expand_question(selected, context)
    assert "\nFollow-up:" in expanded
    assert "How much did we spend" not in expanded
    continued = understand_question(expanded, catalog, today=TODAY, memory=memory)
    assert continued.action == "answer"
    assert continued.metric_id == "transaction_expenditure"
    assert continued.period_label == "2024"
    assert "project" in continued.group_by
    plan = build_plan(continued, continued.primary)
    assert plan is not None and plan.joins == []
    validated = validate_plan(plan, catalog)
    project = next(item for item in validated.group_by if item.output_key == "project")
    assert project.column.source_name == "project_id"
    assert project.table.dataset_name == "expense_transactions"
    chip = "2024 expense_transactions as previously filtered, grouped by project_id."
    from_chip = understand_question(expand_question(chip, context), catalog, today=TODAY, memory=memory)
    assert from_chip.action == "answer"
    assert from_chip.metric_id == "transaction_expenditure"
    assert from_chip.period_label == "2024"
    assert "project" in from_chip.group_by
    assert interpret_cross_dataset(
        None,  # type: ignore[arg-type]
        uuid4(),
        "How much did we spend in 2025?\nFollow-up: What about those projects?",
        catalog,
        memory=memory,
        started=0,
        timeout_ms=1000,
    ) is None


def test_direct_project_grouping_uses_the_expense_table_and_a_missing_key_is_not_offered():
    catalog = northstar_schema()
    direct = understand_question(
        "Show 2024 transaction expenditure grouped by project.",
        catalog,
        today=TODAY,
    )
    assert direct.action == "answer"
    assert direct.metric_id == "transaction_expenditure"
    assert direct.period_label == "2024"
    assert "project" in direct.group_by
    plan = build_plan(direct, direct.primary)
    assert plan is not None and plan.joins == []
    missing = understand_question("Show payments grouped by project.", catalog, today=TODAY)
    assert missing.action == "unsupported"
    assert missing.options == ()
    assert "approved join" in (missing.message or "")


def test_currency_follow_up_keeps_the_period_and_reads_as_a_sentence():
    catalog = northstar_schema()
    memory = _spend_memory(
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        period_label="2025",
        group_by=[],
        filters=[MemoryFilter(kind="currency", operator="eq", value="USD")],
    )
    qar = _follow("What about QAR?", memory)
    assert qar.action == "answer"
    assert qar.metric_id == "transaction_expenditure"
    assert qar.period_label == "2025"
    assert qar.reporting_currency is None
    assert any(item.kind == "currency" and item.value == "QAR" for item in qar.filters)
    eur = _follow("What about EUR?", memory)
    assert any(item.kind == "currency" and item.value == "EUR" for item in eur.filters)
    usd = _follow("What about USD?", memory)
    assert any(item.kind == "currency" and item.value == "USD" for item in usd.filters)
    text = _summary_answer(
        qar,
        qar.primary,
        _rows(rows=({"total_amount": "4022379.09", "currency_code": "QAR"},), currencies_observed=("QAR",)),
    )
    assert text.startswith("In 2025, transaction expenditure recorded in QAR was QAR 4,022,379.09.")
    assert "Capabilities executed" not in text


def test_department_winner_period_comes_from_the_filter_and_is_not_suggested_again():
    memory = _spend_memory(
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        period_label="2025",
    )
    winners = _follow("Which department spent the most?", memory)
    _answer, rows, columns = _ranked(
        winners,
        winners.primary,
        _rows(
            rows=(
                {"department": "Operations", "currency_code": "USD", "total_amount": "80.00"},
                {"department": "Engineering", "currency_code": "USD", "total_amount": "10.00"},
            ),
        ),
        per_period=False,
    )
    assert any(column.key == "period" for column in columns)
    assert rows[0]["period"] == ""
    assert "in 2025" in _answer
    bare = understand_question(
        "Which department had the highest transaction expenditure?",
        northstar_schema(),
        today=TODAY,
    )
    _answer, unscoped, unscoped_columns = _ranked(bare, bare.primary, _rows(), per_period=False)
    assert all(column.key != "period" for column in unscoped_columns)
    assert "period" not in unscoped[0]
    pack = EvidencePack(
        question="Why?",
        route="structured_data",
        required_capabilities=("structured_data",),
        structured=StructuredEvidenceBundle(
            status="answered",
            rows=({"group": "Operations", "amount": "80.00"},),
            continuity=memory,
            row_count=1,
        ),
    )
    suggestions = suggest_questions(pack, ())
    assert "Break that down by department." not in suggestions
    assert "Break that down by vendor." in suggestions


class _DownRouter:
    def route(self, question, catalog):
        raise AssistantError("assistant_unavailable", "The configured model was not found.", status_code=503)


class _CountingSynthesizer:
    def __init__(self) -> None:
        self.calls = 0

    def synthesize(self, pack, conflicts):
        self.calls += 1
        raise AssistantError("assistant_unavailable", "The assistant timed out.", status_code=503)


def test_provider_failures_do_not_invent_a_grounded_answer():
    decision = select_route(
        SimpleNamespace(),
        uuid4(),
        "What is the standard Priority 1 SLA?",
        router=_DownRouter(),
        catalog=RoutingCatalog(),
    )
    assert decision.required_capabilities == ()
    assert "provider_unavailable" in decision.warnings
    routed = compose_assistant_answer(
        OrchestrationResult(question="What is the standard Priority 1 SLA?", routing=decision)
    )
    assert routed.status == "provider_error"
    assert routed.used_fallback is False
    assert routed.citations == ()
    assert "no documents were retrieved" in routed.answer.lower()

    embedding = compose_assistant_answer(
        OrchestrationResult(
            question="What is the standard Priority 1 SLA?",
            routing=RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="SLA"),
            document_error=CapabilityFailure(
                capability="documents",
                code="embedding_unavailable",
                message="The embedding model was not found.",
            ),
        )
    )
    assert embedding.status == "provider_error"
    assert embedding.used_fallback is False
    assert embedding.citations == ()
    assert "no document passages were retrieved" in embedding.answer.lower()
    assert "was not changed" in embedding.answer.lower()

    retrieval = compose_assistant_answer(
        OrchestrationResult(
            question="What is the standard Priority 1 SLA?",
            routing=RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="SLA"),
            document_error=CapabilityFailure(
                capability="documents",
                code="capability_failed",
                message="This knowledge source could not be queried.",
            ),
        )
    )
    assert retrieval.status == "provider_error"
    assert retrieval.used_fallback is False
    assert "not answered from documents" in retrieval.answer.lower()

    kept = compose_assistant_answer(
        OrchestrationResult(
            question="What is the standard Priority 1 SLA?",
            routing=RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="SLA"),
            document_evidence=DocumentEvidenceBundle(
                question="What is the standard Priority 1 SLA?",
                items=(
                    DocumentEvidenceItem(
                        marker=1,
                        document_id=uuid4(),
                        chunk_id=uuid4(),
                        filename="contract.md",
                        chunk_index=0,
                        excerpt="Priority 1 acknowledgement is within 30 minutes.",
                        similarity=0.9,
                    ),
                ),
            ),
        ),
        synthesizer=_CountingSynthesizer(),
    )
    assert kept.used_fallback is True
    assert kept.citations
    assert "30 minutes" in kept.answer
    assert "Capabilities executed" not in kept.answer

    synthesizer = _CountingSynthesizer()
    structured = compose_assistant_answer(
        OrchestrationResult(
            question="What about QAR?",
            routing=RoutingDecision(
                route="structured_data",
                required_capabilities=("structured_data",),
                interpreted_intent="transaction expenditure",
            ),
            structured_result=StructuredQueryResponse(
                status="answered",
                question="What about QAR?",
                interpreted_intent="transaction expenditure for 2025",
                answer="Across 101 matching record(s): Total = QAR 4022379.09.",
                applied_filters=[
                    "expense_transactions.currency = QAR",
                    "expense_transactions.transaction_date between 2025-01-01 and 2025-12-31 (inclusive)",
                ],
                rows=[{"total_amount": "4022379.09", "currency_code": "QAR"}],
                row_count=1,
                matched_record_count=101,
                execution=ExecutionMetadataView(duration_ms=1, statement_timeout_ms=8000, row_limit=50),
            ),
        ),
        synthesizer=synthesizer,
    )
    assert synthesizer.calls == 0
    assert structured.used_fallback is True
    assert structured.answer.startswith("In 2025, transaction expenditure recorded in QAR was QAR 4,022,379.09.")
    assert "Capabilities executed" not in structured.answer
