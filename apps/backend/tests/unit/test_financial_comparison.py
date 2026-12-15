"""Period alignment must not invent money, periods, or currencies."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from relay.structured.evaluation.fixture import northstar_schema
from relay.structured.evaluation.ground_truth import (
    operating_expenses_by_quarter,
    transaction_totals_by_quarter_currency,
)
from relay.structured.query.comparison import AmountPoint, align_series, normalize_period
from relay.structured.query.executor import ExclusionCounts, ExecutionResult
from relay.structured.query.intelligence import try_answer_with_intelligence


def _point(metric, dataset, period, amount, currency, group="", dimension="transaction_date"):
    return AmountPoint(metric, dataset, period, group, currency, Decimal(amount), dimension)


def test_period_labels_align_across_fiscal_and_sql_buckets():
    assert normalize_period("2025 Q1") == "2025-Q1"
    assert normalize_period("2025-Q1") == "2025-Q1"
    assert normalize_period("Q3 2024") == "2024-Q3"
    assert normalize_period("2025") == "2025"


def test_same_period_same_currency_variance_uses_actual_minus_baseline():
    alignment = align_series(
        [_point("department budget", "budgets", "2025", "100.00", "QAR", "Engineering", "fiscal_year")],
        [_point("transaction expenditure", "ledger", "2025", "125.50", "QAR", "Engineering")],
        definitions_compatible=True,
        incompatibility_reason="",
    )
    assert alignment.variance_calculated is True
    assert alignment.rows[0].variance == Decimal("25.50")
    assert alignment.rows[0].variance_percent == Decimal("25.50")
    assert alignment.sign_convention.startswith("Variance = actual")


def test_missing_quarter_is_not_zero_and_cross_currency_has_no_variance():
    alignment = align_series(
        [_point("operating expenses", "summary", "2025-Q1", "10.00", "USD", dimension="fiscal_year")],
        [
            _point("transaction expenditure", "ledger", "2025-Q1", "4.00", "QAR"),
            _point("transaction expenditure", "ledger", "2025-Q2", "8.00", "USD"),
        ],
        definitions_compatible=False,
        incompatibility_reason="Different metrics.",
    )
    assert alignment.variance_calculated is False
    assert all(row.variance is None for row in alignment.rows)
    assert "2025-Q2" in alignment.missing_periods
    assert "2025-Q1" not in alignment.missing_periods
    rendered = [row.left_amount for row in alignment.rows]
    assert Decimal("0") not in [amount for amount in rendered if amount is not None]
    assert all(row.comparable is False for row in alignment.rows)


def test_zero_baseline_skips_percentage_and_duplicates_block_variance():
    zero = align_series(
        [_point("department budget", "budgets", "2025", "0.00", "USD", "Finance", "fiscal_year")],
        [_point("transaction expenditure", "ledger", "2025", "15.00", "USD", "Finance")],
        definitions_compatible=True,
        incompatibility_reason="",
    )
    assert zero.rows[0].variance == Decimal("15.00")
    assert zero.rows[0].variance_percent is None
    duplicate = align_series(
        [
            _point("department budget", "budgets", "2025-Q1", "10", "USD", "Engineering", "fiscal_quarter"),
            _point("department budget", "budgets", "2025-Q1", "12", "USD", "Engineering", "fiscal_quarter"),
        ],
        [_point("transaction expenditure", "ledger", "2025-Q1", "9", "USD", "Engineering")],
        definitions_compatible=True,
        incompatibility_reason="",
    )
    assert duplicate.variance_calculated is False
    assert "Duplicate" in duplicate.rows[0].limitation


def test_missing_currency_does_not_label_a_department_over_budget():
    alignment = align_series(
        [_point("department budget", "budgets", "2025-Q1", "1000", None, "Engineering", "fiscal_quarter")],
        [_point("transaction expenditure", "ledger", "2025-Q1", "2000", "QAR", "Engineering")],
        definitions_compatible=False,
        incompatibility_reason="The budget source does not record a currency.",
    )
    assert alignment.comparable is False
    assert alignment.variance_calculated is False
    assert alignment.rows[0].left_currency is None
    assert "currency" in alignment.reason


def test_unmatched_department_is_named_and_not_dropped():
    alignment = align_series(
        [_point("department budget", "budgets", "2025", "10", "USD", "Engineering", "fiscal_year")],
        [_point("transaction expenditure", "ledger", "2025", "4", "USD", "Marketing")],
        definitions_compatible=True,
        incompatibility_reason="",
    )
    assert "Engineering" in alignment.unmatched_groups
    assert "Marketing" in alignment.unmatched_groups
    assert alignment.variance_calculated is False


def test_answer_uses_independent_quarter_totals_without_a_variance():
    operating = operating_expenses_by_quarter()
    transactions = transaction_totals_by_quarter_currency()
    usd_quarters = {period: amount for (period, currency), amount in transactions.items() if currency == "USD" and period.startswith("2025-")}
    opex_rows = [
        {"period_year": int(period[:4]), "period_quarter": period[-2:], "total_amount": str(operating[period])}
        for period in sorted(operating)
        if period.startswith("2025-")
    ]
    txn_rows = [
        {"period": period, "currency_code": "USD", "total_amount": str(amount)}
        for period, amount in sorted(usd_quarters.items())
    ]

    def _execute(session, workspace_id, validated):
        name = validated.source_table.dataset_name
        if name == "financial_quarterly_summary":
            assert any(str(condition.value) == "2025" for condition in _conditions(validated))
            rows = opex_rows
        elif name == "expense_transactions":
            assert validated.plan.date_ranges
            assert validated.plan.date_ranges[0].start == date(2025, 1, 1)
            rows = txn_rows
        else:
            raise AssertionError(name)
        return ExecutionResult(
            rows=tuple(rows),
            matched_record_count=len(rows),
            total_row_count=len(rows),
            truncated=False,
            duration_ms=1,
            statement_timeout_ms=5000,
            exclusions=ExclusionCounts(),
            warnings=(),
            currencies_observed=("USD",),
        )

    response = try_answer_with_intelligence(
        object(),
        uuid4(),
        "Compare operating expenses and transaction expenditure for 2025.",
        northstar_schema(),
        started=0,
        execute=_execute,
        today=date(2026, 12, 14),
    )
    assert response is not None
    assert response.comparison is not None
    assert response.comparison.mode == "aligned"
    assert response.comparison.variance_calculated is False
    assert response.comparison.comparable is False
    sample = next(row for row in response.rows if row["period"] == "2025-Q1" and row["right_currency"] == "USD")
    assert sample["left_amount"] == f"{operating['2025-Q1'].quantize(Decimal('0.01'))}"
    assert sample["right_amount"] == f"{usd_quarters['2025-Q1'].quantize(Decimal('0.01'))}"
    assert sample["variance"] == ""
    assert "not subtracted" in response.answer.lower() or "no variance" in response.answer.lower()
    assert "2024-Q1" not in {row["period"] for row in response.rows}


def test_budget_comparison_discloses_missing_currency_and_does_not_claim_over_budget():
    def _execute(session, workspace_id, validated):
        name = validated.source_table.dataset_name
        if name == "department_budgets_quarterly":
            rows = [
                {
                    "period_year": 2025,
                    "period_quarter": "Q1",
                    "department": "Engineering",
                    "total_amount": "1248000.00",
                }
            ]
        else:
            rows = [
                {
                    "period": "2025-Q1",
                    "department": "Engineering",
                    "currency_code": "QAR",
                    "total_amount": "900000.00",
                }
            ]
        return ExecutionResult(
            rows=tuple(rows),
            matched_record_count=1,
            total_row_count=1,
            truncated=False,
            duration_ms=1,
            statement_timeout_ms=5000,
            exclusions=ExclusionCounts(),
            warnings=(),
            currencies_observed=("QAR",),
        )

    response = try_answer_with_intelligence(
        object(),
        uuid4(),
        "Compare quarterly department budgets with actual expenditure.",
        northstar_schema(),
        started=0,
        execute=_execute,
        today=date(2026, 12, 14),
    )
    assert response is not None
    assert response.status == "answered"
    assert response.comparison is not None
    assert response.comparison.variance_calculated is False
    assert response.rows[0]["comparable"] == "No"
    assert response.rows[0]["variance"] == ""
    assert "currency" in response.answer.lower()
    assert "over budget" not in response.answer.lower()
    assert "under budget" not in response.answer.lower()


def _conditions(validated):
    filters = validated.plan.filters
    if filters is None:
        return []
    return list(filters.conditions)
