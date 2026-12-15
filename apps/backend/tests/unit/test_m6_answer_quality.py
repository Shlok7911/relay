"""Sentence grounding, citation precision, and analytical answer wording."""

from uuid import uuid4

from relay.assistant.entities import focus_named_department_evidence
from relay.assistant.presentation import present_limitations
from relay.assistant.schemas import DocumentEvidenceBundle, DocumentEvidenceItem, EvidencePack, SynthesisDraft
from relay.assistant.validate import validate_synthesis
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.service import _with_cross_facts


def _item(marker: int, filename: str, excerpt: str) -> DocumentEvidenceItem:
    return DocumentEvidenceItem(
        marker=marker,
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename=filename,
        chunk_index=marker,
        excerpt=excerpt,
        similarity=0.8,
    )


def test_a_citation_must_support_a_kept_sentence():
    overview = _item(1, "company_overview.md", "People & Culture is headed by Priya Nair.")
    leave = _item(2, "leave_and_time_off_policy.md", "Annual leave is 25 working days per full year.")
    pack = EvidencePack(
        question="Who is the department head for People & Culture?",
        route="documents",
        documents=DocumentEvidenceBundle(
            question="Who is the department head for People & Culture?",
            items=(overview, leave),
        ),
    )
    text, citations, dropped = validate_synthesis(
        SynthesisDraft(
            status="answered",
            answer="People & Culture is headed by Priya Nair. [1] Annual leave is 25 working days per full year. [2]",
            used_document_markers=[1, 2],
            inferences=[],
            limitations=[],
            notes="",
        ),
        pack,
    )
    assert "Priya Nair" in text
    assert "25 working days" in text
    assert dropped is False
    extra = validate_synthesis(
        SynthesisDraft(
            status="answered",
            answer="People & Culture is headed by Priya Nair. [1]",
            used_document_markers=[1, 2],
            inferences=[],
            limitations=[],
            notes="",
        ),
        pack,
    )
    assert {item.marker for item in extra[1]} == {1}
    assert extra[2] is False


def test_an_unsupported_sentence_is_dropped_with_its_citation():
    leave = _item(1, "leave_and_time_off_policy.md", "Annual leave is 25 working days per full year.")
    pack = EvidencePack(
        question="Who is the department head for People & Culture?",
        route="documents",
        documents=DocumentEvidenceBundle(question="head", items=(leave,)),
    )
    text, citations, dropped = validate_synthesis(
        SynthesisDraft(
            status="answered",
            answer="The office wifi password is northstar-guest. [1]",
            used_document_markers=[1],
            inferences=[],
            limitations=[],
            notes="",
        ),
        pack,
    )
    assert text == ""
    assert citations == ()
    assert dropped is True


def test_irrelevant_department_excerpt_is_not_kept():
    overview = _item(1, "company_overview.md", "People & Culture is headed by Priya Nair.")
    leave = _item(2, "leave_and_time_off_policy.md", "A department head approves more than 10 consecutive days.")
    focused = focus_named_department_evidence(
        "Who is the department head for People & Culture?",
        (overview, leave),
    )
    kept = [item.filename for item in focused if item.kept]
    assert kept == ["company_overview.md"]


def test_an_empty_result_does_not_repeat_the_missing_record_note():
    notes = present_limitations(
        ("Structured querying returned no matching records for the requested filters.",),
        EvidencePack(question="Only for 2025.", route="structured_data"),
        "No purchase orders were found for 2025. The vendor grouping and date filter were applied successfully.",
    )
    assert notes == ()


def test_cross_dataset_answer_omits_the_join_path():
    memory = StructuredMemory(
        metric_id="purchase_order_total",
        group_by=["vendor"],
        relationship_ids=["0502a397-906d-4ae6-bf0a-e3e2a3aa16e9"],
        join_summary="purchase_orders.vendor_id -> vendor_master.vendor_id",
        source_grain="purchase_orders.total_amount",
    )
    text = _with_cross_facts(
        "The largest total is USD 160404.04.",
        [{"vendor": "Workplace One", "total": 160404.04}],
        memory,
    )
    assert text == "The largest total is USD 160404.04."
    assert "Join path" not in text
    assert "Aggregation grain" not in text
