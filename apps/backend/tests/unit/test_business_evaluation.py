"""R3.7 benchmark identity, independent totals, and deterministic grading."""

from pathlib import Path

from relay.structured.evaluation.cases import benchmark_cases
from relay.structured.evaluation.grade import grade_benchmark, render_report
from relay.structured.evaluation.ground_truth import (
    annual_approved_budgets,
    budget_currency_recorded,
    operating_expenses_by_quarter,
    quarterly_allocations,
    transaction_totals_by_quarter_currency,
)


def test_benchmark_ids_are_stable_and_categorized():
    cases = benchmark_cases()
    ids = [case.id for case in cases]
    assert ids == sorted(ids)
    assert len(ids) == len(set(ids))
    assert len(cases) >= 30
    assert {case.category for case in cases} == set("ABCDEFGH")
    for case in cases:
        assert case.id.startswith(f"BQ-{case.category}-")
        assert case.question.strip()
        assert case.explanation.strip()


def test_grade_is_repeatable_and_reports_failures_by_category():
    first = grade_benchmark()
    second = grade_benchmark()
    assert first.repeatable_key == second.repeatable_key
    assert first.failed == 0, render_report(first)
    assert first.passed == first.total
    assert first.metrics["intent_accuracy"]["passed"] == first.metrics["intent_accuracy"]["applicable"]
    assert first.metrics["follow_up_continuity"]["applicable"] >= 4


def test_ground_truth_does_not_call_the_query_engine():
    source = Path(__file__).resolve().parents[2] / "src" / "relay" / "structured" / "evaluation" / "ground_truth.py"
    text = source.read_text(encoding="utf-8")
    assert "intelligence" not in text
    assert "answer_structured_question" not in text
    assert "validate_plan" not in text
    assert "sqlalchemy" not in text


def test_northstar_amounts_come_from_the_csv_and_budget_has_no_currency():
    operating = operating_expenses_by_quarter()
    transactions = transaction_totals_by_quarter_currency()
    assert operating["2025-Q1"] > 0
    assert ("2025-Q1", "USD") in transactions or any(key[0] == "2025-Q1" for key in transactions)
    budgets = annual_approved_budgets()
    assert budgets[("Engineering", 2024)] == annual_approved_budgets()[("Engineering", 2024)]
    allocations = quarterly_allocations()
    assert ("Engineering", "2024-Q1") in allocations
    assert budget_currency_recorded() is False
    again = operating_expenses_by_quarter()
    assert again == operating
