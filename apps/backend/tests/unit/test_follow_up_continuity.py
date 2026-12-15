"""Follow-up turns keep the selected metric unless the user changes it."""

from datetime import date

from relay.assistant.context import conversation_context_from_answer, resolve_conversation_context
from relay.assistant.schemas import AssistantAnswer, ConversationContext, RoutingCatalog, RoutingDecision
from relay.structured.evaluation.fixture import northstar_schema
from relay.structured.query.continuity import StructuredMemory, clean_memory
from relay.structured.query.intelligence import memory_from_understanding, understand_question

TODAY = date(2026, 12, 14)


def _follow(question: str, memory: StructuredMemory):
    return understand_question(f"ignored\nFollow-up: {question}", northstar_schema(), today=TODAY, memory=memory)


def test_quarter_breakdown_keeps_metric_year_and_date():
    first = understand_question("Show transaction expenditure in 2025.", northstar_schema(), today=TODAY)
    memory = memory_from_understanding(first)
    assert memory is not None
    second = _follow("Break that down by quarter.", memory)
    assert second.action == "answer"
    assert second.metric_id == "transaction_expenditure"
    assert second.period_label == "2025"
    assert second.grain == "quarter"
    assert second.primary is not None
    assert second.primary.date_column is not None
    assert second.primary.date_column.semantic_role == "transaction_date"
    third = _follow("Only Engineering.", memory_from_understanding(second))
    assert any(item.kind == "department" and item.value == "Engineering" for item in third.filters)
    assert third.period_label == "2025"
    assert third.grain == "quarter"
    fourth = _follow("Now show the highest quarter.", memory_from_understanding(third))
    assert fourth.metric_id == "transaction_expenditure"
    assert fourth.extreme == "max"
    assert fourth.period_label == "2025"
    assert any(item.kind == "department" and item.value == "Engineering" for item in fourth.filters)


def test_paid_invoices_keep_the_month_grouping():
    first = understand_question("Show invoice totals by month.", northstar_schema(), today=TODAY)
    second = _follow("Only paid invoices.", memory_from_understanding(first))
    assert second.metric_id == "invoice_total"
    assert second.grain == "month"
    assert any(item.kind == "status" and item.value == "Paid" for item in second.filters)
    assert second.primary.date_column.semantic_role == "invoice_date"


def test_vendor_grouping_replaces_the_previous_group():
    first = understand_question("Show invoice totals by month.", northstar_schema(), today=TODAY)
    memory = memory_from_understanding(first)
    memory = memory.model_copy(update={"group_by": ["department"]})
    second = _follow("Break that down by vendor instead.", memory)
    assert second.metric_id == "invoice_total"
    assert second.group_by == ("vendor",)
    assert "department" not in second.group_by


def test_comparison_follow_up_keeps_both_metrics_and_changes_the_year():
    first = understand_question(
        "Compare operating expenses with transaction expenditure.",
        northstar_schema(),
        today=TODAY,
    )
    second = _follow("Do the same for last year.", memory_from_understanding(first))
    assert second.comparison is True
    assert second.metric_id == "operating_expenses"
    assert second.secondary[0].metric_id == "transaction_expenditure"
    assert second.period_label == "2025"


def test_budget_basis_choice_does_not_invent_a_department():
    chosen = understand_question(
        "Which departments exceeded their budgets?\nUser clarification: Quarterly allocation",
        northstar_schema(),
        today=TODAY,
    )
    assert chosen.action == "answer"
    assert chosen.comparison is True
    assert chosen.budget_stem == "quarterly_allocation"
    assert not any(item.kind == "department" for item in chosen.filters)


def test_budget_basis_survives_a_later_grouping_request():
    chosen = understand_question(
        "Compare department budgets with actual expenditure.\nUser clarification: Quarterly allocation",
        northstar_schema(),
        today=TODAY,
    )
    assert chosen.action == "answer"
    assert chosen.budget_stem == "quarterly_allocation"
    assert chosen.comparison is True
    later = _follow("Now show it by department.", memory_from_understanding(chosen))
    assert later.comparison is True
    assert later.budget_stem == "quarterly_allocation"
    assert "department" in later.group_by


def test_ambiguous_follow_up_asks_instead_of_guessing():
    first = understand_question("Show transaction expenditure in 2025.", northstar_schema(), today=TODAY)
    second = _follow("Compare expenses.", memory_from_understanding(first))
    assert second.action == "clarify"


def test_stale_dataset_and_foreign_metric_are_not_trusted():
    catalog = northstar_schema()
    memory = StructuredMemory(metric_id="transaction_expenditure", dataset_name="missing_dataset", period_label="2025")
    assert understand_question("x\nFollow-up: Break that down by quarter.", catalog, today=TODAY, memory=memory).action == "defer"
    forged = clean_memory(StructuredMemory(metric_id="drop_table", dataset_name="expense_transactions"))
    assert forged is None
    empty = RoutingCatalog()
    resolved = resolve_conversation_context(
        ConversationContext(
            original_question="Show transaction expenditure in 2025.",
            structured_memory=StructuredMemory(metric_id="not_a_metric"),
        ),
        empty,
    )
    assert resolved is not None
    assert resolved.structured_memory is None


def test_answer_context_carries_memory_for_the_same_workspace_only():
    memory = StructuredMemory(
        metric_id="transaction_expenditure",
        period_label="2025",
        dataset_name="expense_transactions",
    )
    answer = AssistantAnswer(
        status="answered",
        question="Show transaction expenditure in 2025.",
        interpreted_intent="transaction expenditure",
        answer="Listed by the ledger.",
        route="structured_data",
        routing=RoutingDecision(route="structured_data", required_capabilities=("structured_data",)),
    )
    built = conversation_context_from_answer(
        answer,
        user_question="Show transaction expenditure in 2025.",
    )
    assert built.structured_memory is None
    from relay.assistant.schemas import StructuredEvidenceBundle

    evidenced = answer.model_copy(
        update={
            "structured_evidence": StructuredEvidenceBundle(
                status="answered",
                continuity=memory,
            )
        }
    )
    carried = conversation_context_from_answer(evidenced, user_question="Show transaction expenditure in 2025.")
    assert carried.structured_memory is not None
    assert carried.structured_memory.metric_id == "transaction_expenditure"
