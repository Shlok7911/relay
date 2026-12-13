"""Citation grades distinguish a supporting extra source from an irrelevant one."""

from uuid import uuid4

from relay.knowledge.eval.cases import EvalCase, load_dataset
from relay.knowledge.eval.grade import grade_answer
from relay.knowledge.eval.metrics import RankedHit
from relay.knowledge.grounding import Citation, GroundedAnswer


def test_regression_dataset_loads_without_changing_the_original_cases():
    original = load_dataset()
    regression = load_dataset(
        __import__("pathlib").Path(__file__).resolve().parents[2]
        / "src"
        / "relay"
        / "knowledge"
        / "eval"
        / "regression"
        / "dataset.json"
    )

    assert len(original) == 55
    assert {case.test_id for case in regression}.isdisjoint({case.test_id for case in original})
    assert any(case.expected_behavior == "partial" for case in regression)
    assert any(case.expected_behavior == "conflict" for case in regression)
    assert any(case.requires_insufficient_evidence for case in regression)


def test_an_extra_source_that_supports_the_claim_is_not_irrelevant():
    case = _case(["meal-policy.md"], "EUR 40")
    answer = _answer(
        "The meal cap is EUR 40 per person. [1] [2]",
        [
            _citation(1, "meal-policy.md", "The meal cap is EUR 40 per person."),
            _citation(2, "handbook.md", "Staff may claim a meal cap of EUR 40 per person."),
        ],
    )

    graded = grade_answer(case, [_ranked()], answer, k=5, threshold=0.25)

    assert graded["citation_correct"] is True
    assert graded["relevant_extra_documents"] == ["handbook.md"]
    assert graded["irrelevant_documents"] == []
    assert graded["irrelevant_document_rate"] == 0


def test_an_unrelated_source_fails_citation_precision():
    case = _case(["meal-policy.md"], "EUR 40")
    answer = _answer(
        "The meal cap is EUR 40 per person. [1]",
        [
            _citation(1, "meal-policy.md", "The meal cap is EUR 40 per person."),
            _citation(2, "hq-snippet.md", "The office opened in 2014."),
        ],
    )

    graded = grade_answer(case, [_ranked()], answer, k=5, threshold=0.25)

    assert graded["citation_correct"] is False
    assert graded["irrelevant_documents"] == ["hq-snippet.md"]
    assert graded["expected_document_precision"] == 0.5


def test_an_invented_answer_to_a_missing_fact_is_not_an_abstention():
    case = EvalCase(
        test_id="missing",
        question="What is the salary?",
        expected_answer="The documents do not state a salary.",
        expected_document_ids=[],
        expected_behavior="insufficient_evidence",
        difficulty="easy",
        category="insufficient_evidence",
        requires_insufficient_evidence=True,
    )
    answer = _answer(
        "The salary is EUR 90000. [1]",
        [_citation(1, "meal-policy.md", "The meal cap is EUR 40 per person.")],
        insufficient=False,
    )

    graded = grade_answer(case, [], answer, k=5, threshold=0.25)

    assert graded["insufficient_evidence_ok"] is False
    assert graded["answer_ok"] is False
    assert graded["citation_correct"] is False


def _case(documents: list[str], evidence: str) -> EvalCase:
    return EvalCase(
        test_id="grade",
        question="What is the meal cap?",
        expected_answer="EUR 40",
        expected_document_ids=documents,
        expected_source_references=[{"document_id": documents[0], "evidence": evidence}],
        expected_behavior="grounded_answer",
        difficulty="easy",
        category="numerical",
    )


def _answer(text: str, citations: list[Citation], *, insufficient: bool = False) -> GroundedAnswer:
    return GroundedAnswer(
        answer=text,
        insufficient_evidence=insufficient,
        citations=tuple(citations),
        inferences=(),
    )


def _citation(marker: int, filename: str, excerpt: str) -> Citation:
    return Citation(
        marker=marker,
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename=filename,
        page=None,
        section=None,
        chunk_index=0,
        excerpt=excerpt,
        similarity=0.9,
    )


def _ranked() -> RankedHit:
    return RankedHit(
        covered_documents=frozenset({"meal-policy.md"}),
        covered_passages=frozenset({"meal"}),
        covered_evidence=frozenset({"meal"}),
        similarity=0.9,
    )
