"""Grounded answers keep cited facts and drop invented ones."""

from uuid import uuid4

from relay.knowledge.fields import labels_from_text
from relay.knowledge.grounding import (
    INSUFFICIENT_ANSWER,
    DraftAnswer,
    DraftConflict,
    answer_from_hits,
    build_messages,
    claim_text_supported,
)
from relay.knowledge.rerank import rerank_hits
from relay.knowledge.retrieve import RetrievedChunk


class _Quote:
    def complete(self, question, evidence):
        first = evidence[0]
        return DraftAnswer(
            sufficient=True,
            answer=f"Reports are due within 30 days. [{first.marker}]",
            used_evidence=(first.marker, 99),
            inferences=("The deadline is strict.",),
        )


class _InventedAmount:
    def complete(self, question, evidence):
        return DraftAnswer(
            sufficient=True,
            answer=f"Everyone gets 40 days. [{evidence[0].marker}]",
            used_evidence=(evidence[0].marker,),
            inferences=("The bonus is 9000.",),
        )


class _Conflict:
    def complete(self, question, evidence):
        markers = tuple(item.marker for item in evidence)
        return DraftAnswer(
            sufficient=True,
            answer=f"One policy says EUR 75. [{markers[0]}] Another says EUR 60. [{markers[1]}]",
            used_evidence=markers,
            inferences=(),
            conflicts=(DraftConflict("The per diem amount differs.", markers),),
        )


def test_prompt_keeps_inferences_and_conflicts_out_of_invented_sources():
    messages = build_messages("What is the per diem?", [_hit("The travel per diem is EUR 75 per day.")])
    instructions = messages[0]["content"]

    assert "Never invent a source" in instructions
    assert "do not choose one version silently" in instructions
    assert "inferences" in instructions


def test_an_unsupported_amount_is_not_returned_as_a_sourced_fact():
    result = answer_from_hits(
        "How much leave?",
        [_hit("Expense reports must be submitted within 30 days.")],
        threshold=0.25,
        generator=_InventedAmount(),
    )

    assert result.insufficient_evidence is True
    assert result.citations == ()
    assert result.inferences == ()
    assert "40" not in result.answer
    assert "9000" not in result.answer
    assert result.answer == INSUFFICIENT_ANSWER


def test_a_paraphrase_that_keeps_the_stated_number_stays_cited():
    hit = _hit("Expense reports must be submitted within 30 days.")
    result = answer_from_hits("When are expenses due?", [hit], threshold=0.25, generator=_Quote())

    assert result.insufficient_evidence is False
    assert result.citations[0].chunk_id == hit.chunk_id
    assert result.citations[0].excerpt == hit.content
    assert "[1]" in result.answer
    assert "30" in result.answer
    assert result.inferences == ("The deadline is strict.",)


class _Silent:
    def complete(self, question, evidence):
        return DraftAnswer(False, "Not enough.", (), ())


def test_numeric_disagreement_is_reported_even_when_the_model_omits_conflicts():
    current = _hit("The travel per diem is EUR 75 per day.", filename="travel-policy.md", version="3", effective="2024-01-01")
    older = _hit("The travel per diem is EUR 60 per day.", filename="travel-policy-2022.md", version="2", effective="2022-06-01")
    result = answer_from_hits("What is the travel per diem?", [current, older], threshold=0.25, generator=_Silent())

    assert result.insufficient_evidence is False
    assert {item.filename for item in result.citations} == {"travel-policy.md", "travel-policy-2022.md"}
    assert result.conflicts
    assert set(result.conflicts[0].markers) == {1, 2}
    assert "75" in result.conflicts[0].summary
    assert "60" in result.conflicts[0].summary


def test_unrelated_amounts_are_not_treated_as_a_policy_conflict():
    stipend = _hit("The travel per diem is EUR 75 per day.", filename="travel-policy.md")
    other = _hit("Staff book travel at least 14 days before departure.", filename="onboarding-sop.md")
    result = answer_from_hits("What is the travel per diem?", [stipend, other], threshold=0.25, generator=_Silent())

    assert result.conflicts == () or "14" not in " ".join(item.summary for item in result.conflicts)


def test_conflicting_amounts_are_kept_with_both_sources():
    current = _hit("The travel per diem is EUR 75 per day.", filename="travel-policy.md", version="3", effective="2024-01-01")
    older = _hit("The travel per diem is EUR 60 per day.", filename="travel-policy-2022.md", version="2", effective="2022-06-01")
    result = answer_from_hits("What is the travel per diem?", [current, older], threshold=0.25, generator=_Conflict())

    assert result.insufficient_evidence is False
    assert [item.filename for item in result.citations] == ["travel-policy.md", "travel-policy-2022.md"]
    assert result.conflicts[0].markers == (1, 2)
    assert "EUR 75" in result.answer
    assert "EUR 60" in result.answer
    assert "version 3" in build_messages("per diem", [replace_marker(current, 1)])[1]["content"]


def test_version_labels_come_only_from_explicit_lines():
    version, effective = labels_from_text("Version: 3\nEffective date: 2024-01-01\nThe version is 9 in passing.")

    assert version == "3"
    assert effective == "2024-01-01"
    assert labels_from_text("The policy was effective in 2024.") == (None, None)


def test_a_keyword_overlap_without_support_is_not_enough():
    excerpt = "Alcohol is not reimbursable. Expense reports must be submitted within 30 days."

    assert claim_text_supported("Alcohol is not reimbursable.", excerpt) is True
    assert claim_text_supported("Alcohol is reimbursable.", excerpt) is False
    assert claim_text_supported("Reports are due within 30 days.", excerpt) is True
    assert claim_text_supported("The office is in Lisbon.", excerpt) is False
    assert claim_text_supported("The stipend is 30.", excerpt) is False
    assert claim_text_supported("Reports are due within thirty days.", excerpt) is True


def test_an_unrelated_negation_does_not_drop_a_supported_table_row():
    excerpt = (
        "4. Approval hierarchy\n"
        "| Above USD 10,000 or unbudgeted commitment | CFO; CEO where delegation requires |\n"
        "No employee may approve their own claim."
    )
    claim = (
        "The employee expense reimbursement policy states a different hierarchy: "
        "above USD 10,000 or an unbudgeted commitment requires CFO, and CEO where delegation requires"
    )
    assert claim_text_supported(claim, excerpt) is True
    assert claim_text_supported("An employee may approve their own claim.", excerpt) is False


def test_identifiers_and_dates_must_appear_in_the_cited_excerpt():
    excerpt = "Contract CTR-2024-014 notice deadline is 60 days before expiry. Effective date: 2024-01-01."

    assert claim_text_supported("CTR-2024-014 requires 60 days notice.", excerpt) is True
    assert claim_text_supported("CTR-2024-099 requires 60 days notice.", excerpt) is False
    assert claim_text_supported("The deadline is 60 days from 2024-01-01.", excerpt) is True
    assert claim_text_supported("The deadline is 60 days from 2025-01-01.", excerpt) is False


def test_booking_windows_that_disagree_are_a_conflict():
    current = _hit("Staff book travel at least 14 days before departure.", filename="travel-policy.md")
    older = _hit("Staff book travel at least 7 days before departure.", filename="travel-policy-2022.md")
    result = answer_from_hits("How many days ahead must staff book travel?", [current, older], threshold=0.25, generator=_Silent())

    assert result.conflicts
    assert "14" in result.conflicts[0].summary
    assert "7" in result.conflicts[0].summary


class _TwoClaims:
    def complete(self, question, evidence):
        marker = evidence[0].marker
        return DraftAnswer(
            sufficient=True,
            answer=f"Reports are due within 30 days. [{marker}] Alcohol is not reimbursable. [{marker}]",
            used_evidence=(marker,),
            inferences=(),
        )


class _TwoSources:
    def complete(self, question, evidence):
        markers = tuple(item.marker for item in evidence)
        return DraftAnswer(
            sufficient=True,
            answer=f"The travel per diem is EUR 75 per day. [{markers[0]}] [{markers[1]}]",
            used_evidence=markers,
            inferences=(),
        )


def test_one_citation_can_support_two_grounded_claims():
    hit = _hit("Expense reports must be submitted within 30 days. Alcohol is not reimbursable.")
    result = answer_from_hits("What are the expense rules?", [hit], threshold=0.25, generator=_TwoClaims())

    assert result.insufficient_evidence is False
    assert len(result.citations) == 1
    assert "30" in result.answer
    assert "not reimbursable" in result.answer.lower()


def test_two_citations_can_support_one_claim_when_both_contain_the_amount():
    current = _hit("The travel per diem is EUR 75 per day.", filename="travel-policy.md")
    copy = _hit("Staff receive a travel per diem of EUR 75 per day.", filename="travel-guide.md")
    result = answer_from_hits("What is the travel per diem?", [current, copy], threshold=0.25, generator=_TwoSources())

    assert result.insufficient_evidence is False
    assert {item.filename for item in result.citations} == {"travel-policy.md", "travel-guide.md"}
    assert result.answer.count("[1]") == 1
    assert result.answer.count("[2]") == 1


def test_unrelated_money_does_not_answer_a_salary_question():
    stipend = _hit("The travel per diem is EUR 75 per day.", filename="travel-policy.md")
    meals = _hit("The meal cap is EUR 40 per person.", filename="expense-policy.md")
    result = answer_from_hits(
        "What is the chief executive salary?",
        [stipend, meals],
        threshold=0.25,
        generator=_Silent(),
    )

    assert result.insufficient_evidence is True
    assert result.citations == ()
    assert result.conflicts == ()
    assert "75" not in result.answer
    assert "40" not in result.answer


def test_an_irrelevant_citation_is_dropped_when_it_does_not_support_the_claim():
    policy = _hit("Expense reports must be submitted within 30 days.", filename="expense-policy.md")
    menu = _hit("Tuesday lunch is grilled fish.", filename="canteen-menu.md")

    class _Both:
        def complete(self, question, evidence):
            return DraftAnswer(
                sufficient=True,
                answer=f"Reports are due within 30 days. [{evidence[0].marker}] [{evidence[1].marker}]",
                used_evidence=tuple(item.marker for item in evidence),
            )

    result = answer_from_hits("When are expense reports due?", [policy, menu], threshold=0.25, generator=_Both())

    assert result.insufficient_evidence is False
    assert [item.filename for item in result.citations] == ["expense-policy.md"]
    assert "30" in result.answer
    assert "fish" not in result.answer.lower()


def test_a_dropped_unsupported_sentence_is_named_as_unknown():
    hit = _hit("Primary caregivers receive 16 weeks of parental leave.")

    class _Partial:
        def complete(self, question, evidence):
            marker = evidence[0].marker
            return DraftAnswer(
                sufficient=True,
                answer=f"Primary caregivers receive 16 weeks of parental leave. [{marker}] Secondary caregivers receive 4 weeks. [{marker}]",
                used_evidence=(marker,),
            )

    result = answer_from_hits(
        "How long is parental leave for primary caregivers, and what is the secondary caregiver allowance?",
        [hit],
        threshold=0.25,
        generator=_Partial(),
    )

    assert result.insufficient_evidence is False
    assert "16" in result.answer
    assert "4" not in result.answer
    assert result.inferences


def test_three_sources_that_disagree_stay_visible():
    amounts = [
        _hit("The meal cap is EUR 40 per person.", filename="meal-policy.md"),
        _hit("The meal cap is EUR 50 per person.", filename="meal-policy-2021.md"),
        _hit("The meal cap is EUR 35 per person.", filename="meal-policy-2019.md"),
    ]
    result = answer_from_hits("What is the meal cap?", amounts, threshold=0.25, generator=_Silent())

    assert result.insufficient_evidence is False
    assert {item.filename for item in result.citations} == {
        "meal-policy.md",
        "meal-policy-2021.md",
        "meal-policy-2019.md",
    }
    assert result.conflicts
    summary = " ".join(item.summary for item in result.conflicts)
    assert "40" in summary
    assert "50" in summary
    assert "35" in summary


def test_eligibility_conditions_that_disagree_are_a_conflict():
    current = _hit("Contractors are eligible for the travel per diem of EUR 75 per day.", filename="travel-policy.md")
    older = _hit("Contractors are not eligible for the travel per diem of EUR 60 per day.", filename="travel-policy-2022.md")
    result = answer_from_hits("Are contractors eligible for the travel per diem?", [current, older], threshold=0.25, generator=_Silent())

    assert result.conflicts
    assert {item.filename for item in result.citations} == {"travel-policy.md", "travel-policy-2022.md"}


def test_effective_dates_are_kept_when_the_amounts_disagree():
    current = _hit(
        "The meal cap is EUR 40 per person.",
        filename="meal-policy.md",
        effective="2024-04-01",
    )
    older = _hit(
        "The meal cap is EUR 50 per person.",
        filename="meal-policy-2021.md",
        effective="2021-01-01",
    )
    result = answer_from_hits("What is the meal cap?", [current, older], threshold=0.25, generator=_Silent())

    rendered = build_messages("What is the meal cap?", [replace_marker(current, 1), replace_marker(older, 2)])[1]["content"]
    assert "effective 2024-04-01" in rendered
    assert "effective 2021-01-01" in rendered
    assert result.conflicts
    assert "40" in result.conflicts[0].summary
    assert "50" in result.conflicts[0].summary


def test_rerank_promotes_the_passage_that_contains_the_identifier():
    distractor = _hit("General travel guidance for staff.", similarity=0.95)
    evidence = _hit("Contract CTR-2024-014 notice deadline is 60 days before expiry.", similarity=0.55)
    ranked = rerank_hits("What is the notice deadline for CTR-2024-014?", [distractor, evidence])

    assert ranked[0].chunk_id == evidence.chunk_id
    assert ranked[0].lexical_score > ranked[1].lexical_score


def _hit(
    content: str,
    *,
    filename: str = "policy.txt",
    similarity: float = 0.9,
    version: str | None = None,
    effective: str | None = None,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid4(),
        document_id=uuid4(),
        chunk_index=0,
        content=content,
        filename=filename,
        page=None,
        section=None,
        similarity=similarity,
        marker=0,
        version=version,
        effective_date=effective,
    )


def replace_marker(hit: RetrievedChunk, marker: int) -> RetrievedChunk:
    from dataclasses import replace

    return replace(hit, marker=marker)
