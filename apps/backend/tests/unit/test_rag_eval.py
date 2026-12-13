"""Metric math, dataset shape, and the retrieval/answer split. No database."""

from uuid import uuid4

from relay.knowledge.eval.cases import corpus_files, load_dataset
from relay.knowledge.eval.grade import grade_answer
from relay.knowledge.eval.hashing import hash_vector
from relay.knowledge.eval.metrics import RankedHit, latency_summary, metric_at_k, summarise
from relay.knowledge.eval.runner import _ranked
from relay.knowledge.grounding import Citation, GroundedAnswer
from relay.knowledge.retrieve import RetrievedChunk

REQUIRED_CATEGORIES = {
    "direct_factual",
    "policy",
    "numerical",
    "multi_document",
    "comparison",
    "historical",
    "procedural",
    "ambiguous",
    "insufficient_evidence",
    "conflict",
}


def test_dataset_covers_the_required_categories_without_duplicate_ids():
    cases = load_dataset()

    assert len(cases) >= 50
    assert len({case.test_id for case in cases}) == len(cases)
    assert REQUIRED_CATEGORIES <= {case.category for case in cases}
    assert any(case.requires_insufficient_evidence for case in cases)
    assert any(case.expected_behavior == "conflict" for case in cases)
    assert all(case.expected_answer for case in cases)


def test_a_document_hit_is_not_a_passage_or_evidence_hit():
    cases = {case.test_id: case for case in load_dataset()}
    employee = cases["R2-002"]
    headquarters = _chunk("hq-guide.md", "Headquarters", "Northwind Sample Group keeps its headquarters in Lisbon, Portugal.")
    workforce = _chunk("hq-guide.md", "Workforce", "The company baseline lists 420 employees.")

    missed = _ranked(headquarters, employee)
    found = _ranked(workforce, employee)

    assert missed.covered_documents
    assert not missed.covered_passages
    assert not missed.covered_evidence
    assert found.covered_documents and found.covered_passages and found.covered_evidence


def test_metrics_do_not_treat_the_first_document_hit_as_passage_success():
    hits = [
        RankedHit(frozenset({"hq-guide.md"}), frozenset(), frozenset(), 0.9),
        RankedHit(frozenset({"hq-guide.md"}), frozenset({"hq-guide.md:0"}), frozenset({"hq-guide.md:0"}), 0.4),
    ]

    document = metric_at_k(hits, 1, "covered_documents", 1)
    passage = metric_at_k(hits, 1, "covered_passages", 1)
    evidence = metric_at_k(hits, 2, "covered_evidence", 1)

    assert document["hit_rate"] == 1.0
    assert document["mrr"] == 1.0
    assert passage["hit_rate"] == 0.0
    assert passage["mrr"] == 0.0
    assert evidence["recall"] == 1.0
    assert evidence["mrr"] == 0.5
    assert metric_at_k(hits, 2, "covered_passages", 1)["precision"] == 0.5


def test_empty_relevance_is_left_out_of_the_average():
    summary = summarise(
        [
            {"precision": None, "recall": None, "mrr": None, "hit_rate": None},
            {"precision": 1.0, "recall": 1.0, "mrr": 1.0, "hit_rate": 1.0},
        ]
    )

    assert summary["cases"] == 1
    assert summary["recall"] == 1.0


def test_answer_failures_are_not_labeled_as_retrieval_failures():
    case = next(item for item in load_dataset() if item.test_id == "R2-012")
    ranked = [RankedHit(frozenset({"expense-policy.md"}), frozenset({"p"}), frozenset({"e"}), 0.8)]
    invented = GroundedAnswer(
        answer="Expense reports are due within 90 days.",
        insufficient_evidence=False,
        citations=(_citation("Expense reports must be submitted within 30 days."),),
        inferences=(),
    )
    missed = grade_answer(case, [], invented, k=5, threshold=0.25)
    answered = grade_answer(case, ranked, invented, k=5, threshold=0.25)

    assert missed["failure_stage"] == "retrieval"
    assert missed["reason"] == "not_in_top_k"
    assert answered["failure_stage"] == "answer"
    assert answered["reason"] == "answer_not_supported"


def test_citation_markers_are_not_treated_as_unsupported_numbers():
    case = next(item for item in load_dataset() if item.test_id == "R2-002")
    ranked = [RankedHit(frozenset({"hq-guide.md"}), frozenset({"p"}), frozenset({"e"}), 0.8)]
    answer = GroundedAnswer(
        answer="The company baseline lists 420 employees. [1]",
        insufficient_evidence=False,
        citations=(
            Citation(
                marker=1,
                document_id=uuid4(),
                chunk_id=uuid4(),
                filename="hq-guide.md",
                page=None,
                section="Workforce",
                chunk_index=0,
                excerpt="Workforce\n\nThe company baseline lists 420 employees.",
                similarity=0.8,
            ),
        ),
        inferences=(),
    )

    graded = grade_answer(case, ranked, answer, k=5, threshold=0.25)

    assert graded["answer_ok"] is True
    assert graded["grounded"] is True
    assert graded["unsupported_claim"] is False


def test_provider_errors_are_not_counted_as_answer_failures():
    case = next(item for item in load_dataset() if item.test_id == "R2-012")
    ranked = [RankedHit(frozenset({"expense-policy.md"}), frozenset({"p"}), frozenset({"e"}), 0.8)]
    graded = grade_answer(case, ranked, None, k=5, threshold=0.25, error="The assistant answer was truncated.")

    assert graded["failure_stage"] == "provider"
    assert graded["reason"] == "provider_error"
    assert graded["answer_ok"] is False
    assert graded["answer_checked"] is False


def test_insufficient_evidence_is_an_answer_success_when_nothing_is_cited():
    case = next(item for item in load_dataset() if item.test_id == "R2-044")
    answer = GroundedAnswer("Not enough.", True, (), ())

    graded = grade_answer(case, [], answer, k=5, threshold=0.25)

    assert graded["answer_ok"] is True
    assert graded["failure_stage"] is None


def test_expected_answers_are_not_copied_into_the_model_prompt():
    from relay.knowledge.grounding import build_messages

    case = next(item for item in load_dataset() if item.test_id == "R2-012")
    messages = build_messages(case.question, [_chunk("expense-policy.md", "Expense reports", "Expense reports must be submitted within 30 days.")])
    blob = "\n".join(item["content"] for item in messages)

    assert case.question in blob
    assert "Expense reports must be submitted within 30 days." in blob
    assert "key facts" not in blob.lower()
    assert "expected_answer" not in blob


def test_corpus_loader_leaves_spreadsheets_for_later(tmp_path):
    (tmp_path / "notes.md").write_text("# A\n\nHello.\n", encoding="utf-8")
    (tmp_path / "sheet.csv").write_text("a,b\n", encoding="utf-8")
    (tmp_path / "book.xlsx").write_bytes(b"not-a-workbook")

    assert [path.name for path in corpus_files(tmp_path)] == ["notes.md"]


def test_latency_summary_includes_p95_when_the_sample_is_large_enough():
    summary = latency_summary([10.0, 20.0, 30.0, 40.0, 100.0])

    assert summary["average"] == 40.0
    assert summary["p50"] == 30.0
    assert summary["p95"] == 100.0
    assert latency_summary([])["p95"] is None


def test_hash_embeddings_are_stable_and_full_width():
    first = hash_vector("parental leave")
    second = hash_vector("parental leave")

    assert first == second
    assert len(first) == 1536
    assert abs(sum(value * value for value in first) - 1.0) < 1e-6


def _chunk(filename: str, section: str, content: str) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid4(),
        document_id=uuid4(),
        chunk_index=0,
        content=content,
        filename=filename,
        page=None,
        section=section,
        similarity=0.5,
        marker=0,
    )


def _citation(excerpt: str) -> Citation:
    return Citation(
        marker=1,
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename="expense-policy.md",
        page=None,
        section="Expense reports",
        chunk_index=0,
        excerpt=excerpt,
        similarity=0.8,
    )
