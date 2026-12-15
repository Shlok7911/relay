"""M5 conversational hardening: continuity, role planning, and empty results."""

from datetime import date
from uuid import uuid4

from relay.assistant.context import conversation_context_from_answer, is_follow_up, prepare_turn
from relay.assistant.entities import planner_question, profile_from_evidence, refine_entity_answer
from relay.assistant.orchestrator import select_route
from relay.assistant.schemas import (
    AssistantAnswer,
    ConversationContext,
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    EvidencePack,
    RoutingCatalog,
    StructuredEvidenceBundle,
)
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.continuity import StructuredMemory, parse_follow_up
from relay.structured.query.llm import align_functional_role_plan, empty_result_explanation
from relay.structured.query.plan import ColumnSelection, FilterCondition, FilterGroup, StructuredQueryPlan, TableRef

TODAY = date(2026, 12, 15)
LEAVE = "What does our leave policy say?"
ELIGIBILITY = "What are the eligibility requirements for taking time off?"
PO = "Show purchase orders by vendor."


def _context(**overrides) -> ConversationContext:
    payload = dict(
        original_question=LEAVE,
        interpreted_intent="Leave policy",
        last_route="documents",
        last_status="answered",
        subject_label="leave policy",
        subject_kind="topic",
    )
    payload.update(overrides)
    return ConversationContext(**payload)


def _memory() -> StructuredMemory:
    return StructuredMemory(
        metric_id="purchase_order_total",
        aggregation="sum",
        group_by=["vendor"],
        reporting_currency="USD",
        relationship_ids=["0502a397-906d-4ae6-bf0a-e3e2a3aa16e9"],
        result_limit=200,
        dataset_name="purchase_orders",
    )


def _column(table_id, name, role, inferred="string", samples=()):
    return CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=0,
        source_name=name,
        inferred_type=inferred,
        semantic_role=role,
        semantic_label=name,
        semantic_confidence=0.9,
        semantic_origin="system",
        validation_status="inferred",
        null_count=0,
        distinct_count=2,
        duplicate_count=0,
        sample_values=tuple(samples),
    )


def test_semantic_follow_up_does_not_require_the_same_keywords():
    turn = prepare_turn(ELIGIBILITY, _context(), today=TODAY)
    assert is_follow_up(ELIGIBILITY, LEAVE)
    assert turn.kind == "continuation"
    assert turn.use_memory is False
    assert turn.latest_question == ELIGIBILITY
    assert "Follow-up: What are the eligibility requirements for taking time off?" in turn.retrieval_question
    assert LEAVE in turn.retrieval_question


def test_short_independent_question_after_a_long_topic_stays_fresh():
    long_topic = _context(
        original_question=LEAVE,
        interpreted_intent="Annual leave, sick leave, maternity, paternity, and carry-forward",
        applied_filters=["year = 2024"],
        structured_memory=_memory(),
    )
    question = "What is the office wifi password?"
    turn = prepare_turn(question, long_topic, today=TODAY)
    assert turn.kind == "independent"
    assert turn.use_memory is False
    assert LEAVE not in turn.retrieval_question
    assert "2024" not in turn.retrieval_question
    assert "purchase_order" not in turn.retrieval_question


def test_person_question_after_structured_analytics_drops_the_query():
    context = _context(
        original_question=PO,
        interpreted_intent="Purchase orders by vendor",
        subject_label="purchase orders",
        subject_kind="metric",
        structured_memory=_memory(),
        applied_filters=["po_date = 2024"],
        last_route="structured_data",
    )
    turn = prepare_turn("Who is our HR lead?", context, today=TODAY)
    assert turn.kind == "independent"
    assert turn.use_memory is False
    assert "vendor" not in turn.retrieval_question
    assert "USD" not in turn.retrieval_question


def test_topic_switch_after_consecutive_follow_ups_starts_fresh():
    context = _context(original_question=LEAVE, last_status="answered")
    first = prepare_turn(ELIGIBILITY, context, today=TODAY)
    assert first.kind == "continuation"
    switched = prepare_turn("Who handles payroll?", context, today=TODAY)
    assert switched.kind == "independent"
    assert switched.use_memory is False
    assert LEAVE not in switched.retrieval_question


def test_ambiguous_pronoun_after_several_people_asks_instead_of_guessing():
    answer = AssistantAnswer(
        question="Who handles procurement?",
        answer="Several people match that question: Daniel Walker, Isabella Lee. Which person do you mean?",
        route="hybrid",
        status="clarification_needed",
    )
    context = conversation_context_from_answer(
        answer,
        user_question="Who handles procurement?",
        previous=None,
        followed_up=False,
    )
    assert context.subject_kind == "topic"
    assert context.subject_label == "procurement"
    turn = prepare_turn("What's her email?", context, today=TODAY)
    assert turn.kind == "unresolved"
    assert "which person" in turn.scope_note.lower()
    assert "procurement" not in turn.retrieval_question.lower() or turn.kind == "unresolved"


def test_a_new_question_after_clarification_is_not_the_clarification_answer():
    context = _context(
        original_question="Who handles procurement?",
        pending_clarification="Which person do you mean?",
        pending_options=["Daniel Walker", "Isabella Lee", "Liam Okafor", "Priya Chen", "Zara Shah"],
        subject_label="procurement",
        subject_kind="topic",
        last_status="clarification_needed",
    )
    chosen = prepare_turn("Daniel Walker", context, today=TODAY)
    assert chosen.kind == "clarification"
    assert chosen.retrieval_question == "Who is Daniel Walker?"
    assert chosen.use_memory is False
    assert "User clarification:" not in chosen.retrieval_question

    department = prepare_turn("Which department do the Procurement Specialists belong to?", context, today=TODAY)
    assert department.kind == "independent"
    assert department.use_memory is False
    assert "User clarification:" not in department.retrieval_question
    assert department.latest_question == "Which department do the Procurement Specialists belong to?"


def test_partial_answer_still_accepts_a_real_continuation():
    context = _context(last_status="partial")
    turn = prepare_turn(ELIGIBILITY, context, today=TODAY)
    assert turn.kind == "continuation"
    assert turn.use_memory is False
    fresh = prepare_turn("How many employees do we have?", context, today=TODAY)
    assert fresh.kind == "independent"


def test_bonus_eligibility_does_not_inherit_the_leave_policy():
    turn = prepare_turn("What are the eligibility requirements for the bonus scheme?", _context(), today=TODAY)
    assert turn.kind == "independent"
    assert LEAVE not in turn.retrieval_question


def test_follow_up_changes_only_the_named_dimension():
    year = parse_follow_up("Only for 2025.", today=TODAY)
    assert year.period_label == "2025"
    assert year.replace_period is True
    assert year.filters == []
    assert year.new_metric is None
    assert year.replace_group is None
    assert year.result_limit is None

    quarter = parse_follow_up("Break that down by quarter.", today=TODAY)
    assert quarter.grain == "quarter"
    assert quarter.replace_period is False
    assert quarter.new_metric is None
    assert quarter.filters == []

    top = parse_follow_up("Show the top three.", today=TODAY)
    assert top.result_limit == 3
    assert top.new_metric is None
    assert top.replace_period is False
    assert top.filters == []

    context = _context(
        original_question=PO,
        subject_kind="metric",
        subject_label="purchase orders",
        structured_memory=_memory(),
        last_route="structured_data",
    )
    kept = prepare_turn("Only for 2025.", context, today=TODAY)
    assert kept.kind == "structured_follow_up"
    assert kept.use_memory is True


def test_empty_result_uses_ordinary_language():
    text = empty_result_explanation(
        question="Only for 2025.",
        interpreted_intent=(
            "Continue purchase_order_total on purchase_orders at grain purchase_orders.total_amount. "
            "Approved path: vendor_id -> vendor_id. Limit 200. "
            "Source currency stays grouped and is not converted."
        ),
        applied_filters=["purchase_orders.po_date between 2025-01-01 and 2025-12-31 (inclusive)"],
        groupings=["vendor"],
    )
    assert text == (
        "No purchase orders were found for 2025. "
        "The vendor grouping and date filter were applied successfully."
    )
    assert "Continue" not in text
    assert "purchase_order_total" not in text
    assert "Approved path" not in text


def test_empty_wording_is_not_reused_for_an_unsupported_question():
    text = empty_result_explanation(
        question="Add USD and QAR together.",
        interpreted_intent="Currencies are not combined.",
        applied_filters=[],
        groupings=[],
    )
    assert "applied successfully" not in text
    assert "Continue" not in text


def test_functional_name_does_not_become_a_department_filter():
    table_id = uuid4()
    dataset_id = uuid4()
    department = _column(table_id, "department", "department", samples=("Operations", "People & Culture"))
    title = _column(table_id, "job_title", "job_title")
    name = _column(table_id, "employee_name", "name")
    table = CatalogTable(
        id=table_id,
        dataset_id=dataset_id,
        dataset_name="employee_directory",
        version_id=uuid4(),
        version_number=1,
        filename="employee_directory.csv",
        name="employee_directory",
        position=0,
        row_count=10,
        column_count=3,
        blank_row_count=0,
        suggested_domain="hr",
        domain_confidence=0.9,
        columns=(department, title, name),
    )
    catalog = WorkspaceCatalog(tables=(table,))
    plan = StructuredQueryPlan(
        interpreted_intent="People who handle procurement",
        source=TableRef(dataset_id=dataset_id, table_id=table_id),
        select=[ColumnSelection(table_id=table_id, column_id=name.id)],
        filters=FilterGroup(
            conditions=[
                FilterCondition(table_id=table_id, column_id=department.id, operator="eq", value="Procurement"),
            ]
        ),
    )
    guarded = align_functional_role_plan("Who handles procurement?", plan, catalog)
    assert guarded.filters is not None
    values = [(item.column_id, item.operator, item.value) for item in guarded.filters.conditions]
    assert (department.id, "eq", "Procurement") not in values
    assert (title.id, "contains", "procurement") in values


def test_named_department_filter_is_preserved():
    table_id = uuid4()
    dataset_id = uuid4()
    department = _column(table_id, "department", "department", samples=("Procurement", "Operations"))
    table = CatalogTable(
        id=table_id,
        dataset_id=dataset_id,
        dataset_name="departments",
        version_id=uuid4(),
        version_number=1,
        filename="departments.csv",
        name="departments",
        position=0,
        row_count=2,
        column_count=1,
        blank_row_count=0,
        suggested_domain="hr",
        domain_confidence=0.9,
        columns=(department,),
    )
    plan = StructuredQueryPlan(
        interpreted_intent="Procurement department",
        source=TableRef(dataset_id=dataset_id, table_id=table_id),
        select=[ColumnSelection(table_id=table_id, column_id=department.id)],
        filters=FilterGroup(
            conditions=[
                FilterCondition(table_id=table_id, column_id=department.id, operator="eq", value="Procurement"),
            ]
        ),
    )
    guarded = align_functional_role_plan("Who handles the procurement department?", plan, WorkspaceCatalog(tables=(table,)))
    assert guarded.filters is not None
    assert guarded.filters.conditions[0].value == "Procurement"
    assert guarded.filters.conditions[0].column_id == department.id


def test_procurement_hint_does_not_ask_for_a_procurement_department():
    hinted = planner_question("Who handles procurement?")
    assert "job title" in hinted.lower()
    assert "procurement department exists" not in hinted.lower()
    membership = planner_question("Which department do the Procurement Specialists belong to?")
    assert "job title" in membership.lower()
    assert "not a department" in membership.lower()


def test_role_membership_uses_the_hybrid_lookup():
    class _Router:
        def route(self, question, catalog):
            raise AssertionError("role membership should not use the capability router")

    decision = select_route(
        object(),
        uuid4(),
        "Which department do the Procurement Specialists belong to?",
        router=_Router(),
        catalog=RoutingCatalog(),
    )
    assert decision.route == "hybrid"


def test_specialists_in_one_department_are_not_collapsed_to_one_person():
    pack = EvidencePack(
        question="Which department do the Procurement Specialists belong to?",
        route="hybrid",
        structured=StructuredEvidenceBundle(
            status="answered",
            rows=(
                {"employee_name": "Daniel Walker", "job_title": "Procurement Specialist", "department": "Operations"},
                {"employee_name": "Isabella Lee", "job_title": "Procurement Specialist", "department": "Operations"},
            ),
            row_count=2,
            matched_record_count=2,
        ),
    )
    text, notes = refine_entity_answer(pack.question, "Daniel Walker handles procurement.", pack, kind="independent")
    assert notes == ("role_department",)
    assert text == "Procurement Specialists belong to Operations."
    assert "Daniel Walker" not in text


def test_department_head_does_not_inherit_a_department_duty():
    pack = EvidencePack(
        question="Who is our HR lead?",
        route="hybrid",
        documents=DocumentEvidenceBundle(
            question="Who is our HR lead?",
            items=(
                DocumentEvidenceItem(
                    marker=1,
                    document_id=uuid4(),
                    chunk_id=uuid4(),
                    filename="company_overview.md",
                    section="Organization",
                    chunk_index=1,
                    excerpt=(
                        "Department heads own cost-centre performance. "
                        "People & Culture, headed by Priya Nair, owns hiring policy. "
                        "Priya Nair approves extended leave."
                    ),
                    similarity=0.8,
                ),
            ),
        ),
        structured=StructuredEvidenceBundle(
            status="answered",
            rows=({"department": "People & Culture", "department_head": "Priya Nair"},),
            row_count=1,
            matched_record_count=1,
        ),
    )
    profile = profile_from_evidence(pack, "Who is our HR lead?")
    assert "Priya Nair approves extended leave." in profile
    assert "cost-centre" not in profile
    assert "owns hiring policy" not in profile


def test_conflicting_contact_values_are_not_picked():
    pack = EvidencePack(
        question="What's her email?",
        route="hybrid",
        scope_note="Subject: Priya Nair.",
        documents=DocumentEvidenceBundle(
            question="What's her email?",
            items=(
                DocumentEvidenceItem(
                    marker=1,
                    document_id=uuid4(),
                    chunk_id=uuid4(),
                    filename="handbook.md",
                    section="Contacts",
                    chunk_index=1,
                    excerpt="Priya Nair priya.nair@example.com",
                    similarity=0.7,
                ),
            ),
        ),
        structured=StructuredEvidenceBundle(
            status="answered",
            rows=({"department_head": "Priya Nair", "email": "priya.nair@northstar.example"},),
            row_count=1,
            matched_record_count=1,
        ),
    )
    text, _notes = refine_entity_answer(
        "What's her email?",
        "Her email is priya.nair@example.com.",
        pack,
        kind="reference",
    )
    assert "do not agree" in text.lower()
    assert "example.com" not in text
