"""Conversation scope, entity profiles, and latest-question answers."""

from datetime import date
from uuid import uuid4

from relay.assistant.context import expand_question, is_follow_up, prepare_turn
from relay.assistant.entities import profile_from_evidence, refine_entity_answer
from relay.assistant.orchestrator import select_route
from relay.assistant.schemas import (
    ConversationContext,
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    EvidencePack,
    RoutingCatalog,
    StructuredEvidenceBundle,
)
from relay.structured.query.continuity import StructuredMemory, parse_follow_up

TODAY = date(2026, 12, 15)
LEAVE = "What does our leave policy say?"
HR = "Who is our HR lead?"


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
        dataset_name="purchase_orders",
    )


def test_independent_question_does_not_carry_the_previous_topic_or_filters():
    context = _context(structured_memory=_memory(), applied_filters=["vendor = Northwind"])
    assert is_follow_up(HR, LEAVE) is False
    turn = prepare_turn(HR, context, today=TODAY)
    assert turn.kind == "independent"
    assert turn.use_memory is False
    assert turn.continuity == "fresh"
    assert LEAVE not in turn.retrieval_question
    assert "Northwind" not in turn.retrieval_question
    assert "Follow-up:" not in turn.retrieval_question
    assert turn.latest_question == HR


def test_pronoun_follow_up_uses_the_person_and_not_an_earlier_policy():
    context = _context(
        original_question=HR,
        interpreted_intent="HR lead",
        subject_label="HR lead",
        subject_kind="person",
        structured_memory=_memory(),
    )
    turn = prepare_turn("What's her email?", context, today=TODAY)
    assert turn.kind == "reference"
    assert turn.use_memory is False
    assert "HR lead" in turn.retrieval_question
    assert "email" in turn.retrieval_question.lower()
    assert LEAVE not in turn.retrieval_question
    assert "purchase_order" not in turn.retrieval_question
    assert turn.latest_question == "What's her email?"


def test_sick_leave_continues_a_leave_question_and_not_a_person():
    leave = prepare_turn("What about sick leave?", _context(), today=TODAY)
    assert leave.kind == "continuation"
    assert leave.use_memory is False
    assert "Follow-up: What about sick leave?" in leave.retrieval_question
    assert leave.latest_question == "What about sick leave?"
    assert "only the latest question" in leave.scope_note.lower()

    person = _context(original_question=HR, subject_label="HR lead", subject_kind="person")
    switched = prepare_turn("What about sick leave?", person, today=TODAY)
    assert switched.kind == "independent"
    assert "HR lead" not in switched.retrieval_question


def test_structured_follow_up_keeps_memory_and_an_unrelated_person_question_drops_it():
    context = _context(
        original_question="Show purchase orders by vendor.",
        interpreted_intent="Purchase orders by vendor",
        subject_label="purchase orders",
        subject_kind="metric",
        structured_memory=_memory(),
        applied_filters=["status = Open"],
    )
    follow = prepare_turn("Only for 2025.", context, today=TODAY)
    assert follow.kind == "structured_follow_up"
    assert follow.use_memory is True
    assert "Follow-up: Only for 2025." in follow.retrieval_question
    assert "Show purchase orders by vendor." in follow.retrieval_question

    fresh = prepare_turn(HR, context, today=TODAY)
    assert fresh.kind == "independent"
    assert fresh.use_memory is False
    assert "2025" not in fresh.retrieval_question


def test_only_for_a_year_does_not_become_a_department_named_for():
    delta = parse_follow_up("Only for 2025.", today=TODAY)
    assert delta.recognized
    assert delta.period_label == "2025"
    assert delta.filters == []


def test_analytic_follow_up_still_expands_without_structured_memory():
    original = "What was the total engineering expenditure in 2025?"
    follow = "Break that down by quarter."
    assert is_follow_up(follow, original)
    expanded = expand_question(
        follow,
        ConversationContext(
            original_question=original,
            interpreted_intent="Sum engineering expenditure in 2025",
            applied_filters=["department = Engineering"],
        ),
    )
    assert original in expanded
    assert "Follow-up: Break that down by quarter." in expanded


def test_unresolved_pronoun_asks_instead_of_guessing():
    turn = prepare_turn("What's her email?", _context(), today=TODAY)
    assert turn.kind == "unresolved"
    assert turn.continuity == "clarification"
    assert "which person" in turn.scope_note.lower()


def test_entity_question_uses_documents_and_structured_records():
    class _Router:
        def route(self, question, catalog):
            raise AssertionError("the capability router should not choose an entity question")

    decision = select_route(object(), uuid4(), HR, router=_Router(), catalog=RoutingCatalog())
    assert decision.route == "hybrid"
    department = select_route(
        object(),
        uuid4(),
        "department of Priya Nair",
        router=_Router(),
        catalog=RoutingCatalog(),
    )
    assert department.route == "hybrid"
    assert decision.required_capabilities == ("documents", "structured_data")

    approval = select_route(
        object(),
        uuid4(),
        "Who can approve a USD 40,000 commitment?",
        router=_Router(),
        catalog=RoutingCatalog(),
    )
    assert approval.route == "documents"


def test_profile_uses_recorded_fields_and_does_not_invent_contact_details():
    pack = EvidencePack(
        question=HR,
        route="hybrid",
        documents=DocumentEvidenceBundle(
            question=HR,
            items=(
                DocumentEvidenceItem(
                    marker=1,
                    document_id=uuid4(),
                    chunk_id=uuid4(),
                    filename="company_overview.md",
                    section="Organization",
                    chunk_index=1,
                    excerpt=(
                        "| Department | Head |\n| --- | --- |\n"
                        "| People & Culture | Priya Nair |\n"
                        "Priya Nair owns cost-centre performance for People & Culture."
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
    profile = profile_from_evidence(pack, HR)
    assert "Priya Nair" in profile
    assert "People & Culture" in profile
    assert "Department head" in profile
    assert "@" not in profile
    assert "phone" not in profile.lower()
    refined, notes = refine_entity_answer(HR, "Priya Nair.", pack, kind="independent")
    assert refined == "Priya Nair is the department head for People & Culture."
    assert "department_head" in notes


def test_attribute_follow_up_returns_only_the_requested_gap():
    pack = EvidencePack(
        question="What's her email?",
        route="hybrid",
        scope_note="Subject: HR lead. Answer only the latest question.",
        structured=StructuredEvidenceBundle(
            status="answered",
            rows=({"department": "People & Culture", "department_head": "Priya Nair"},),
            row_count=1,
            matched_record_count=1,
        ),
    )
    text, notes = refine_entity_answer(
        "What's her email?",
        "Priya Nair is the HR lead. Annual leave is 25 working days. Email: priya.nair@example.com.",
        pack,
        kind="reference",
    )
    assert "attribute_scope" in notes or "removed_unverified_contact" in notes
    assert "25" not in text
    assert "example.com" not in text
    assert "an email address" in text.lower()
    assert "a email" not in text.lower()


def test_heading_fragment_is_not_substituted_for_a_person():
    pack = EvidencePack(
        question=HR,
        route="documents",
        documents=DocumentEvidenceBundle(
            question=HR,
            items=(
                DocumentEvidenceItem(
                    marker=1,
                    document_id=uuid4(),
                    chunk_id=uuid4(),
                    filename="sop-010.md",
                    section="Approval requirements",
                    chunk_index=1,
                    excerpt="Approval requirements\n\nHR Operations lead",
                    similarity=0.9,
                ),
            ),
        ),
    )
    text, notes = refine_entity_answer(
        HR,
        "That role is not named in the retrieved passages.",
        pack,
        kind="independent",
    )
    assert "Approval requirements" not in text
    assert "latest_question_scope" not in notes


def test_hr_lookup_asks_for_the_department_head_record():
    from relay.assistant.entities import entity_document_query, planner_question

    assert entity_document_query(HR) == "People and Culture department head organization"
    hinted = planner_question(HR)
    assert "department" in hinted.lower()
    assert "letters HR" in hinted


def test_several_people_are_not_collapsed_to_one_guess():
    pack = EvidencePack(
        question="Who handles procurement?",
        route="hybrid",
        structured=StructuredEvidenceBundle(
            status="answered",
            rows=(
                {"first_name": "Daniel", "last_name": "Walker", "job_title": "Procurement Specialist"},
                {"first_name": "Isabella", "last_name": "Lee", "job_title": "Procurement Specialist"},
            ),
            row_count=2,
            matched_record_count=2,
        ),
    )
    text, notes = refine_entity_answer("Who handles procurement?", "Daniel Walker.", pack, kind="independent")
    assert notes == ("ambiguous_entity",)
    assert "Daniel Walker" in text
    assert "Isabella Lee" in text
    assert "which person" in text.lower()
