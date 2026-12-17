"""Conversational document answers stay grounded and readable."""

from uuid import uuid4

from relay.assistant.schemas import (
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    EvidencePack,
    OrchestrationResult,
    RoutingDecision,
    SynthesisDraft,
)
from relay.assistant.synthesis import compose_assistant_answer
from relay.assistant.validate import validate_synthesis


LEAVE_TABLE = """
## 2. Leave entitlement matrix
| Leave type | Global company baseline | Eligibility / evidence | Approval |
|---|---|---|---|
| Annual leave | 25 working days per full year, pro-rated | Employees; request in HR portal | Manager |
| Sick leave | Up to 10 company-paid working days per year | Notify manager promptly | Manager records |
""".strip()

DISPUTE = (
    "Disputed invoices are held; undisputed portion may be paid if contract permits. "
    "Payment runs twice monthly."
)


class _Scripted:
    def __init__(self, draft: SynthesisDraft) -> None:
        self._draft = draft

    def synthesize(self, pack, conflicts):
        return self._draft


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


def _documents(question: str, items: tuple[DocumentEvidenceItem, ...], **kwargs) -> OrchestrationResult:
    routing = RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="Policy question")
    return OrchestrationResult(
        question=question,
        routing=routing,
        document_evidence=DocumentEvidenceBundle(question=question, items=items, **kwargs),
    )


def test_disputed_invoice_wording_stays_on_documents_and_totals_do_not():
    from relay.assistant.orchestrator import _documented_invoice_rule, select_route
    from relay.assistant.errors import AssistantError
    from relay.assistant.schemas import RoutingCatalog

    class _DownRouter:
        def route(self, question, catalog):
            raise AssistantError("assistant_unavailable", "The configured model was not found.", status_code=503)

    assert _documented_invoice_rule("What happens when an invoice is disputed?")
    assert _documented_invoice_rule("Can the undisputed portion of an invoice be paid?")
    assert not _documented_invoice_rule("What are the invoice totals?")
    assert not _documented_invoice_rule("What is the total of disputed invoices?")
    decision = select_route(
        object(),
        uuid4(),
        "What happens when an invoice is disputed?",
        router=_DownRouter(),
        catalog=RoutingCatalog(),
    )
    assert decision.route == "documents"
    assert decision.required_capabilities == ("documents",)


def test_procurement_truncation_does_not_warn_when_the_requirement_was_retrieved():
    answer = compose_assistant_answer(
        _documents(
            "Summarise the procurement approval process.",
            (
                _item(
                    "Above USD 25,000: three written bids and a scoring matrix are required.",
                    filename="procurement_and_purchasing_policy.md",
                ),
                _item(
                    "Buyer validates sourcing threshold and quotes before the purchase order is issued",
                    filename="ops-sop-003_procurement_approvals.md",
                    marker=2,
                ),
            ),
            truncated_markers=(2,),
        )
    )
    assert answer.status == "answered"
    assert "three written bids" in answer.answer
    assert answer.limitations == ()


def test_leave_table_becomes_a_structured_answer_without_invented_rows():
    answer = compose_assistant_answer(_documents("What is our leave policy?", (_item(LEAVE_TABLE),)))
    assert answer.status == "answered"
    assert answer.used_fallback is True
    assert "Annual leave:" in answer.answer
    assert "25 working days per full year, pro-rated" in answer.answer
    assert "Sick leave:" in answer.answer
    assert "10 company-paid working days" in answer.answer
    assert "Eligibility" not in answer.answer
    assert "Approval" not in answer.answer
    assert "HR portal" not in answer.answer
    assert "Casual leave" not in answer.answer
    assert "Document evidence" not in answer.answer
    assert "[1]" not in answer.answer
    assert answer.citations[0].marker == 1
    assert answer.citations[0].excerpt == LEAVE_TABLE
    assert answer.limitations == ()


def test_specific_leave_question_uses_only_the_matching_row():
    answer = compose_assistant_answer(
        _documents("How many annual leave days do employees receive?", (_item(LEAVE_TABLE),))
    )
    assert "25 working days per full year, pro-rated" in answer.answer
    assert "Sick leave" not in answer.answer
    assert "Bereavement" not in answer.answer


def test_dispute_process_stays_in_complete_sentences():
    answer = compose_assistant_answer(
        _documents(
            "What happens when an invoice is disputed?",
            (_item(DISPUTE, filename="procurement_and_purchasing_policy.md", section="Invoice controls"),),
        )
    )
    assert "Disputed invoices are held" in answer.answer
    assert not answer.answer.startswith("**")
    assert "undisputed portion may be paid if contract permits" in answer.answer
    assert answer.answer.rstrip().endswith(".")
    assert "retrieved excerpts" not in answer.answer.lower()


def test_partial_gap_is_plain_language_and_citations_remain():
    evidence = _documents(
        "Who can approve a USD 40,000 commitment, and what procurement requirements apply?",
        (
            _item(
                "A department head and the finance controller approve commitments from USD 10,001 to USD 50,000.",
                filename="financial_management_policy.md",
            ),
        ),
        coverage_gaps=(
            "The retrieved passages do not include the procurement requirement. That part is unanswered.",
        ),
    )
    answer = compose_assistant_answer(evidence)
    assert answer.status == "partial"
    assert "USD 10,001" in answer.answer
    assert "The available documents do not establish the procurement requirement." in answer.answer
    assert "retrieved passages" not in answer.answer.lower()
    assert "similarity" not in answer.answer.lower()
    assert answer.limitations == ()
    assert answer.citations


def test_generic_truncation_does_not_force_a_partial_warning():
    excerpt = "Annual leave is 25 working days per full year for employees" + (" and managers" * 30)
    assert excerpt[-1] not in ".!?"
    answer = compose_assistant_answer(
        _documents("What is annual leave?", (_item(excerpt),), truncated_markers=(1,))
    )
    assert answer.status == "answered"
    assert answer.limitations == ()
    assert "stops before" not in answer.answer.lower()
    assert "25 working days" in answer.answer


def test_missing_policy_does_not_invent_a_rule():
    routing = RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="Conduct")
    answer = compose_assistant_answer(
        OrchestrationResult(
            question="What is our workplace misconduct policy?",
            routing=routing,
            document_evidence=DocumentEvidenceBundle(question="What is our workplace misconduct policy?"),
        )
    )
    assert answer.status == "insufficient_evidence"
    assert "do not establish" in answer.answer.lower()
    assert "does not prove" not in answer.answer.lower()
    assert not any(token in answer.answer.lower() for token in ("25 working", "dismissed", "warning"))


def test_synthesis_keeps_citations_after_markers_leave_the_prose():
    pack_result = _documents(
        "What is annual leave?",
        (_item("Annual leave is 25 working days per full year, pro-rated."),),
    )
    answer = compose_assistant_answer(
        pack_result,
        synthesizer=_Scripted(
            SynthesisDraft(
                status="answered",
                answer=(
                    "**Annual leave**\n"
                    "Annual leave is 25 working days per full year, pro-rated. [1]\n\n"
                    "In summary, annual leave is 25 working days per full year. [1]"
                ),
                used_document_markers=[1],
                inferences=[],
                limitations=["No continuation beyond the retrieved excerpts was supplied."],
                notes="",
            )
        ),
    )
    assert answer.used_fallback is False
    assert answer.status == "answered"
    assert "[1]" not in answer.answer
    assert "25 working days" in answer.answer
    assert "**Annual leave**" not in answer.answer
    assert answer.answer.lower().count("25 working days") == 1
    assert answer.citations[0].marker == 1
    assert answer.limitations == ()


def test_generic_missing_policy_limitation_is_rewritten_not_dropped_silently():
    pack_result = _documents(
        "What is our workplace misconduct policy?",
        (_item("Employees must treat colleagues with respect.", filename="conduct.md"),),
    )
    answer = compose_assistant_answer(
        pack_result,
        synthesizer=_Scripted(
            SynthesisDraft(
                status="partial",
                answer="Employees must treat colleagues with respect. [1]",
                used_document_markers=[1],
                inferences=[],
                limitations=[
                    "No workplace misconduct policy evidence was supplied. "
                    "Missing evidence does not prove a policy does not exist."
                ],
                notes="",
            )
        ),
    )
    assert answer.status == "partial"
    assert answer.limitations == ("The available documents do not establish the workplace misconduct policy.",)
    assert "does not prove" not in " ".join(answer.limitations).lower()
    assert "retrieved" not in " ".join(answer.limitations).lower()


def test_validation_still_drops_unsupported_numbers_and_keeps_grounded_headings():
    item = _item("Annual leave is 25 working days per full year, pro-rated.")
    pack = EvidencePack(
        question="What is annual leave?",
        route="documents",
        documents=DocumentEvidenceBundle(question="What is annual leave?", items=(item,)),
    )
    kept, citations, dropped = validate_synthesis(
        SynthesisDraft(
            status="answered",
            answer="**Annual leave**\nAnnual leave is 25 working days per full year, pro-rated. [1]",
            used_document_markers=[1],
            inferences=[],
            limitations=[],
            notes="",
        ),
        pack,
    )
    assert "Annual leave" in kept
    assert "25" in kept
    assert citations[0].chunk_id == item.chunk_id
    assert dropped is False

    rejected, empty, removed = validate_synthesis(
        SynthesisDraft(
            status="answered",
            answer="The CEO salary is QAR 900000 [1].",
            used_document_markers=[1],
            inferences=[],
            limitations=[],
            notes="",
        ),
        pack,
    )
    assert removed is True
    assert "900000" not in rejected
    assert empty == () or "CEO" not in rejected
