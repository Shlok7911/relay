"""R3.8 ground truth, normalization, plan grading, and answer faithfulness."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from relay.structured.evaluation.attribution import FAILURE_TYPES, attribute
from relay.structured.evaluation.cases import BENCHMARK_VERSION, benchmark_cases
from relay.structured.evaluation.expectations import expectation_for, expected_case_ids
from relay.structured.evaluation.execute_grade import _grade_response
from relay.structured.evaluation.grade import grade_benchmark
from relay.structured.evaluation.ground_truth import (
    boundary_dates_present,
    budget_currency_audit,
    quantize_money,
    transaction_facts,
)
from relay.structured.evaluation.normalize import compare_facts, money_tokens
from relay.structured.evaluation.plan_grade import grade_plans
from relay.structured.evaluation.ground_truth import SourceFact
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.intelligence import understand_question
from pathlib import Path


def test_benchmark_is_extended_and_versioned():
    cases = benchmark_cases()
    assert BENCHMARK_VERSION == "r3.8"
    assert 50 <= len(cases) <= 60
    assert len(expected_case_ids()) >= 40
    ids = [case.id for case in cases]
    assert ids == sorted(ids)


def test_ground_truth_modules_do_not_import_the_query_engine():
    root = Path(__file__).resolve().parents[2] / "src" / "relay" / "structured" / "evaluation"
    for name in ("ground_truth.py", "expectations.py", "normalize.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert "from relay.structured.query" not in text
        assert "import relay.structured.query" not in text
        assert "answer_structured_question" not in text


def test_money_is_quantized_to_cents_and_counts_stay_exact():
    assert quantize_money(Decimal("10.005")) == Decimal("10.01")
    assert quantize_money(Decimal("10.004")) == Decimal("10.00")
    expected = (SourceFact(group="Engineering", count=25),)
    actual = (SourceFact(group="Engineering", count=24),)
    deltas = compare_facts(expected, actual)
    assert deltas and deltas[0].kind == "count"
    assert compare_facts((SourceFact(currency="QAR", amount=Decimal("10.005")),), (SourceFact(currency="QAR", amount=Decimal("10.01")),)) == []


def test_missing_extra_and_duplicate_groups_are_visible():
    expected = (
        SourceFact(period="2025-Q1", currency="QAR", amount=Decimal("1.00")),
        SourceFact(period="2025-Q1", currency="USD", amount=Decimal("2.00")),
    )
    actual = (SourceFact(period="2025-Q1", currency="QAR", amount=Decimal("1.00")),)
    kinds = {item.kind for item in compare_facts(expected, actual)}
    assert "missing_group" in kinds
    try:
        compare_facts(
            (
                SourceFact(currency="USD", amount=Decimal("1.00")),
                SourceFact(currency="USD", amount=Decimal("2.00")),
            ),
            (),
        )
    except ValueError as exc:
        assert "Duplicate" in str(exc)
    else:
        raise AssertionError("Conflicting duplicate groups were accepted.")


def test_currency_totals_stay_separate_and_dates_are_inclusive():
    facts = transaction_facts(year=2025)
    currencies = {fact.currency for fact in facts}
    assert currencies >= {"QAR", "USD", "GBP"}
    assert len(facts) == len(currencies)
    bounds = boundary_dates_present()
    assert bounds["includes_2025_01_01"] or bounds["includes_2025_12_31"]
    only_2025 = transaction_facts(year=2025)
    through_2024 = transaction_facts(year=2024)
    assert only_2025 != through_2024
    assert {fact.period for fact in transaction_facts(year=2025, grain="quarter")} <= {
        "2025-Q1",
        "2025-Q2",
        "2025-Q3",
        "2025-Q4",
    }


def test_not_recorded_currency_matches_a_blank_currency():
    assert compare_facts(
        (SourceFact(group="Engineering", amount=Decimal("1.00")),),
        (SourceFact(group="Engineering", currency="Not recorded", amount=Decimal("1.00")),),
    ) == []


def test_rank_by_department_does_not_invent_a_department_filter():
    from relay.structured.evaluation.fixture import northstar_schema

    found = understand_question(
        "Rank departments by actual expenditure.",
        northstar_schema(),
        today=date(2026, 12, 14),
    )
    assert found.action == "answer"
    assert not any(item.kind == "department" for item in found.filters)


def test_budget_currency_stays_unavailable():
    audit = budget_currency_audit()
    assert audit["currency_column_present"] is False
    assert audit["applied_to_budget_rows"] is False
    assert audit["decision"] == "currency_unavailable"


def test_plan_grade_matches_the_extended_benchmark():
    report = grade_plans()
    assert report.failed == 0, report.failures


def test_intent_grade_still_passes():
    report = grade_benchmark()
    assert report.failed == 0


def test_answer_grade_rejects_an_invented_total_and_a_combined_currency():
    expected = expectation_for("BQ-A-001")
    assert expected is not None
    invented = _response(
        "Transaction expenditure 2025: USD 1.00. Currencies were not combined. Calculation: sum of amount.",
        rows=[],
    )
    failures = _grade_response(expected, expected.case_id, invented, turn=0)
    assert any(item.failure_type in {"synthesis_failure", "sql_failure", "aggregation_failure"} for item in failures)
    combined = sum((fact.amount or Decimal(0) for fact in expected.facts), Decimal(0))
    text = f"Transaction expenditure 2025: {combined}. Currencies were not combined."
    tokens = money_tokens(text)
    assert combined.quantize(Decimal("0.01")) in tokens or any(token == combined.quantize(Decimal("0.01")) for token in tokens)


def test_headcount_does_not_require_a_hire_date_and_joining_does():
    catalog = _employee_catalog()
    headcount = understand_question("How many employees are in the company?", catalog, today=date(2026, 12, 14))
    assert headcount.action == "answer"
    assert headcount.metric_id == "employee_count"
    assert headcount.aggregation == "count"
    joining = understand_question("Show employee joining counts by year.", catalog, today=date(2026, 12, 14))
    assert joining.action == "unsupported"
    assert "hire" in (joining.message or "").lower()


def test_failure_attribution_names_the_stage_and_the_correction():
    item = attribute("BQ-A-001", "What was our transaction expenditure in 2025?", "sql_failure", "10.00", "9.00", "ledger")
    assert item.failure_type in FAILURE_TYPES
    rendered = item.as_dict()
    assert rendered["corrective_action"]
    assert rendered["case_id"] == "BQ-A-001"
    assert "expected" in rendered and "actual" in rendered


def _response(answer: str, rows: list[dict]):
    return SimpleNamespace(
        status="answered",
        answer=answer,
        datasets_used=[SimpleNamespace(dataset_name="expense_transactions", filename="expense_transactions.csv")],
        comparison=None,
        matched_record_count=0,
        rows=rows,
        execution=SimpleNamespace(truncated=False),
    )


def _employee_catalog() -> WorkspaceCatalog:
    table_id = uuid4()
    columns = (
        CatalogColumn(
            id=uuid4(),
            table_id=table_id,
            ordinal=0,
            source_name="employee_ref",
            inferred_type="string",
            semantic_role=None,
            semantic_label=None,
            semantic_confidence=None,
            semantic_origin="unresolved",
            validation_status="unresolved",
            null_count=0,
            distinct_count=2,
            duplicate_count=0,
        ),
        CatalogColumn(
            id=uuid4(),
            table_id=table_id,
            ordinal=1,
            source_name="department",
            inferred_type="string",
            semantic_role="department",
            semantic_label=None,
            semantic_confidence=0.9,
            semantic_origin="system",
            validation_status="inferred",
            null_count=0,
            distinct_count=2,
            duplicate_count=0,
        ),
    )
    table = CatalogTable(
        id=table_id,
        dataset_id=uuid4(),
        dataset_name="employee_reference",
        version_id=uuid4(),
        version_number=1,
        filename="employee_reference.csv",
        name="employee_reference",
        position=0,
        row_count=2,
        column_count=2,
        blank_row_count=0,
        suggested_domain="employees",
        domain_confidence=0.9,
        columns=columns,
    )
    return WorkspaceCatalog(tables=(table,))
