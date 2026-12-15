"""Clarification replies resolve a department head instead of repeating an earlier topic."""

from datetime import date
from uuid import uuid4

from relay.assistant.context import conversation_context_from_answer, prepare_turn
from relay.assistant.entities import department_head_sentence, refine_entity_answer, several_department_heads
from relay.assistant.schemas import (
    AssistantAnswer,
    ConversationContext,
    EvidencePack,
    RoutingDecision,
    StructuredEvidenceBundle,
)
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.llm import align_department_head_decision
from relay.structured.query.plan import PlannerDecision

TODAY = date(2026, 6, 15)
LEAVE = "What does our leave policy say?"


def _context(**kwargs) -> ConversationContext:
    base = dict(original_question=LEAVE, last_status="answered", subject_label=LEAVE, subject_kind="topic")
    base.update(kwargs)
    return ConversationContext(**base)


def test_department_choice_does_not_reuse_the_leave_question():
    context = _context(
        original_question="Who is the department head?",
        pending_clarification="There are several department heads, so which department do you mean?",
        pending_options=("Engineering", "People & Culture"),
        last_status="clarification_needed",
        subject_label="department head",
        subject_kind="topic",
    )
    turn = prepare_turn("People & Culture", context, today=TODAY)
    assert turn.kind == "clarification"
    assert turn.use_memory is False
    assert turn.retrieval_question == "Who is the department head for People & Culture?"
    assert "leave" not in turn.retrieval_question.lower()
    assert "User clarification:" not in turn.retrieval_question


def test_currency_clarification_stays_on_the_metric():
    context = _context(
        original_question="What was total spend?",
        pending_clarification="Which currency should be used?",
        subject_label="spend",
        subject_kind="metric",
    )
    turn = prepare_turn("Filter to QAR", context, today=TODAY)
    assert turn.retrieval_question.startswith("What was total spend?")
    assert "User clarification: Filter to QAR" in turn.retrieval_question


def test_a_new_question_owns_its_own_clarification():
    previous = ConversationContext(original_question=LEAVE, last_status="answered")
    answer = AssistantAnswer(
        status="clarification_needed",
        question="Who is the department head?",
        interpreted_intent="Organisational entity",
        answer="There are several department heads, so which department do you mean?",
        route="hybrid",
        routing=RoutingDecision(
            route="hybrid",
            required_capabilities=("documents", "structured_data"),
            clarification_question="There are several department heads, so which department do you mean?",
            clarification_options=("People & Culture", "Engineering"),
        ),
    )
    built = conversation_context_from_answer(
        answer,
        user_question="Who is the department head?",
        previous=previous,
        followed_up=False,
    )
    assert built.original_question == "Who is the department head?"
    assert LEAVE not in (built.original_question or "")
    assert built.pending_clarification


def test_one_department_row_is_the_head_sentence():
    pack = EvidencePack(
        question="Who is the department head for People & Culture?",
        route="hybrid",
        structured=StructuredEvidenceBundle(
            status="answered",
            rows=({"department": "People & Culture", "department_head": "Priya Nair"},),
            row_count=1,
            matched_record_count=1,
        ),
    )
    assert department_head_sentence(pack.question, pack) == "Priya Nair is the department head for People & Culture."
    text, notes = refine_entity_answer(
        pack.question,
        "The leave policy sets annual leave at 25 working days. missing evidence: Structured querying needs a missing constraint before records can be compared.",
        pack,
        kind="clarification",
    )
    assert text == "Priya Nair is the department head for People & Culture."
    assert notes == ("department_head",)
    assert "leave" not in text.lower()
    assert "missing evidence" not in text.lower()


def test_several_heads_ask_which_department():
    pack = EvidencePack(
        question="Who is the department head?",
        route="hybrid",
        structured=StructuredEvidenceBundle(
            status="answered",
            rows=(
                {"department": "Engineering", "department_head": "Maya Chen"},
                {"department": "People & Culture", "department_head": "Priya Nair"},
            ),
            row_count=2,
            matched_record_count=2,
        ),
    )
    text = several_department_heads(pack.question, pack)
    assert "which department" in text.lower()
    assert "Priya Nair" in text
    assert "People & Culture" in text


def test_named_department_replaces_a_clarification_plan():
    table_id = uuid4()
    dataset_id = uuid4()
    department = CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=1,
        source_name="department",
        inferred_type="string",
        semantic_role="department",
        semantic_label=None,
        semantic_confidence=None,
        semantic_origin="header",
        validation_status="valid",
        null_count=0,
        distinct_count=2,
        duplicate_count=0,
        sample_values=("Engineering", "People & Culture"),
    )
    head = CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=2,
        source_name="department_head",
        inferred_type="string",
        semantic_role=None,
        semantic_label=None,
        semantic_confidence=None,
        semantic_origin="header",
        validation_status="valid",
        null_count=0,
        distinct_count=2,
        duplicate_count=0,
    )
    table = CatalogTable(
        id=table_id,
        dataset_id=dataset_id,
        dataset_name="department_master",
        version_id=uuid4(),
        version_number=1,
        filename="department_master.csv",
        name="department_master",
        position=0,
        row_count=2,
        column_count=2,
        blank_row_count=0,
        suggested_domain="hr",
        domain_confidence=0.9,
        columns=(department, head),
    )
    catalog = WorkspaceCatalog(tables=(table,))
    decision = PlannerDecision(
        status="clarification",
        clarification_question="Which named person (department head) should I look up?",
        interpreted_intent="Department head lookup",
    )
    aligned = align_department_head_decision(
        "Who is the department head for People & Culture?",
        decision,
        catalog,
    )
    assert aligned.status == "plan"
    assert aligned.plan is not None
    assert aligned.plan.source.table_id == table_id
    assert aligned.plan.aggregations == []
    assert aligned.plan.filters is not None
    condition = aligned.plan.filters.conditions[0]
    assert condition.column_id == department.id
    assert condition.value == "People & Culture"
    assert {item.column_id for item in aligned.plan.select} == {department.id, head.id}


def test_hr_lead_uses_people_and_culture():
    table_id = uuid4()
    dataset_id = uuid4()
    department = CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=1,
        source_name="department",
        inferred_type="string",
        semantic_role="department",
        semantic_label=None,
        semantic_confidence=None,
        semantic_origin="header",
        validation_status="valid",
        null_count=0,
        distinct_count=2,
        duplicate_count=0,
        sample_values=("Engineering", "People & Culture"),
    )
    head = CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=2,
        source_name="department_head",
        inferred_type="string",
        semantic_role=None,
        semantic_label=None,
        semantic_confidence=None,
        semantic_origin="header",
        validation_status="valid",
        null_count=0,
        distinct_count=2,
        duplicate_count=0,
    )
    table = CatalogTable(
        id=table_id,
        dataset_id=dataset_id,
        dataset_name="department_master",
        version_id=uuid4(),
        version_number=1,
        filename="department_master.csv",
        name="department_master",
        position=0,
        row_count=2,
        column_count=2,
        blank_row_count=0,
        suggested_domain="hr",
        domain_confidence=0.9,
        columns=(department, head),
    )
    aligned = align_department_head_decision(
        "Who is our HR lead?",
        PlannerDecision(status="clarification", clarification_question="Which person?"),
        WorkspaceCatalog(tables=(table,)),
    )
    assert aligned.plan is not None
    assert aligned.plan.filters is not None
    assert aligned.plan.filters.conditions[0].value == "People & Culture"


def test_unrelated_plan_is_left_alone():
    decision = PlannerDecision(status="clarification", clarification_question="Which currency?")
    kept = align_department_head_decision("Show purchase orders by vendor.", decision, WorkspaceCatalog())
    assert kept.status == "clarification"
    assert kept.clarification_question == "Which currency?"
