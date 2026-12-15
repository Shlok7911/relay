"""Numerical expectations for benchmark cases.

Every figure is produced by ground_truth.py from the Northstar CSVs.
This module does not import the query planner, compiler, or executor.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from relay.structured.evaluation.ground_truth import (
    SourceFact,
    annual_budget_facts,
    employee_facts,
    highest_annual_budget,
    invoice_facts,
    invoice_row_facts,
    operating_facts,
    project_row_facts,
    quarterly_allocation_facts,
    transaction_facts,
    transaction_row_facts,
    winning_facts,
)


@dataclass(frozen=True)
class Expectation:
    case_id: str
    turn: int
    status: str
    kind: str
    methodology: str
    facts: tuple[SourceFact, ...] = ()
    matched_count: int | None = None
    no_variance: bool = False
    disclosures: tuple[str, ...] = ()
    dataset_hints: tuple[str, ...] = ()
    allow_dataset_clarification: bool = False


def expectation_for(case_id: str, turn: int = 0) -> Expectation | None:
    builder = _BUILDERS.get((case_id, turn))
    if builder is None:
        return None
    return builder()


def expected_case_ids() -> tuple[str, ...]:
    return tuple(dict.fromkeys(case_id for case_id, _turn in _BUILDERS))


def _value(
    case_id: str,
    *,
    turn: int = 0,
    kind: str = "aggregate",
    methodology: str,
    facts: tuple[SourceFact, ...] = (),
    matched_count: int | None = None,
    disclosures: tuple[str, ...] = (),
    dataset_hints: tuple[str, ...] = (),
    no_variance: bool = False,
    status: str = "answered",
    allow_dataset_clarification: bool = False,
) -> Expectation:
    return Expectation(
        case_id=case_id,
        turn=turn,
        status=status,
        kind=kind,
        methodology=methodology,
        facts=facts,
        matched_count=matched_count,
        no_variance=no_variance,
        disclosures=disclosures,
        dataset_hints=dataset_hints,
        allow_dataset_clarification=allow_dataset_clarification,
    )


def _message(
    case_id: str,
    status: str,
    methodology: str,
    disclosures: tuple[str, ...],
    *,
    turn: int = 0,
) -> Expectation:
    return _value(
        case_id,
        turn=turn,
        status=status,
        kind="message",
        methodology=methodology,
        disclosures=disclosures,
    )


_LEDGER = (
    "Sum of expense_transactions.amount grouped by the source currency column. "
    "transaction_date is inclusive. Negative refunds remain in the total. Currencies are not converted."
)
_OPERATING = (
    "Sum of financial_quarterly_summary.operating_expenses_usd. "
    "The source column is USD. This is not the transaction ledger."
)
_INVOICE = "Sum of invoices.total_amount using invoice_date and the recorded currency. Payment date is not used."
_EMPLOYEES = "Count of employee_reference.csv rows. No hire date exists in that file, so this is headcount, not a joining trend."
_SPLIT = ("Currencies were not combined.",)
_USD = ("USD",)
_NO_VARIANCE = ("No variance",)
_NO_CURRENCY = ("No currency is recorded",)


def _tx(case_id: str, **kwargs) -> Expectation:
    year = kwargs.get("year")
    return _value(
        case_id,
        methodology=_LEDGER + (f" Year filter {year}." if year else " All years."),
        facts=transaction_facts(**kwargs),
        disclosures=_SPLIT,
        dataset_hints=("expense",),
    )


def _ops(case_id: str, *, year: int | None = None, by_quarter: bool = False) -> Expectation:
    return _value(
        case_id,
        methodology=_OPERATING + (f" Fiscal year {year}." if year else " All fiscal years."),
        facts=operating_facts(year=year, by_quarter=by_quarter),
        disclosures=_USD,
        dataset_hints=("financial",),
    )


def _comparison(case_id: str, *, year: int | None, turn: int = 0) -> Expectation:
    left = tuple(fact.__class__(**{**fact.__dict__, "side": "left"}) for fact in operating_facts(year=year, by_quarter=True))
    right_kwargs = {"grain": "quarter"}
    if year is not None:
        right_kwargs["year"] = year
    right = tuple(
        SourceFact(
            period=fact.period,
            group=fact.group,
            currency=fact.currency,
            amount=fact.amount,
            side="right",
        )
        for fact in transaction_facts(**right_kwargs)
    )
    return _value(
        case_id,
        turn=turn,
        kind="comparison",
        methodology=(
            "Operating expenses and transaction expenditure are calculated separately from their own files, "
            "then aligned by quarter. They stay different metrics, so variance must not be calculated."
        ),
        facts=left + right,
        no_variance=True,
        disclosures=_NO_VARIANCE,
        dataset_hints=("financial", "expense"),
    )


def _budget_quarter(case_id: str) -> Expectation:
    left = tuple(
        SourceFact(period=fact.period, group=fact.group, amount=fact.amount, side="left")
        for fact in quarterly_allocation_facts()
    )
    right = tuple(
        SourceFact(
            period=fact.period,
            group=fact.group,
            currency=fact.currency,
            amount=fact.amount,
            side="right",
        )
        for fact in transaction_facts(grain="quarter", by_department=True)
    )
    return _value(
        case_id,
        kind="comparison",
        methodology=(
            "Quarterly allocation comes from department_budgets_quarterly.csv and has no currency. "
            "Actual expenditure is the ledger amount by department, quarter, and currency. "
            "Variance is unavailable."
        ),
        facts=left + right,
        no_variance=True,
        disclosures=_NO_VARIANCE + ("does not record a currency",),
        dataset_hints=("budget", "expense"),
    )


def _budget_annual(case_id: str) -> Expectation:
    left = tuple(
        SourceFact(period=fact.period, group=fact.group, amount=fact.amount, side="left")
        for fact in annual_budget_facts()
    )
    right = tuple(
        SourceFact(
            period=fact.period,
            group=fact.group,
            currency=fact.currency,
            amount=fact.amount,
            side="right",
        )
        for fact in transaction_facts(grain="year", by_department=True)
    )
    return _value(
        case_id,
        kind="comparison",
        methodology=(
            "Annual approved budget is the stable per-department-year figure. "
            "It is not the sum of the repeated quarterly copies, and it has no currency. "
            "Transaction expenditure is summed by department, year, and currency."
        ),
        facts=left + right,
        no_variance=True,
        disclosures=_NO_VARIANCE + ("does not record a currency",),
        dataset_hints=("budget", "expense"),
    )


_BUILDERS = {
    ("BQ-A-001", 0): lambda: _tx("BQ-A-001", year=2025),
    ("BQ-A-003", 0): lambda: _value(
        "BQ-A-003",
        kind="aggregate",
        methodology=_EMPLOYEES,
        facts=employee_facts(),
        dataset_hints=("employee",),
        allow_dataset_clarification=True,
    ),
    ("BQ-A-004", 0): lambda: _value(
        "BQ-A-004",
        methodology=_INVOICE + " All invoice years.",
        facts=invoice_facts(),
        disclosures=_USD,
        dataset_hints=("invoice",),
    ),
    ("BQ-A-005", 0): lambda: _value(
        "BQ-A-005",
        kind="winners",
        methodology="Maximum annual approved budget by department. The repeated quarterly value is not summed. No currency is recorded.",
        facts=highest_annual_budget(),
        disclosures=_NO_CURRENCY,
        dataset_hints=("budget",),
    ),
    ("BQ-A-006", 0): lambda: _tx("BQ-A-006", year=2024),
    ("BQ-A-007", 0): lambda: _ops("BQ-A-007", year=2025),
    ("BQ-A-008", 0): lambda: _value(
        "BQ-A-008",
        methodology=_EMPLOYEES + " Department filter Engineering.",
        facts=employee_facts(department="Engineering"),
        dataset_hints=("employee",),
        allow_dataset_clarification=True,
    ),
    ("BQ-A-009", 0): lambda: _value(
        "BQ-A-009",
        methodology=_INVOICE + " Invoice year 2026.",
        facts=invoice_facts(year=2026),
        disclosures=_USD,
        dataset_hints=("invoice",),
    ),
    ("BQ-B-001", 0): lambda: _value(
        "BQ-B-001",
        kind="rows",
        methodology=_LEDGER + " Filters: department Engineering, currency QAR, amount greater than 10000. Rows are not summed.",
        facts=transaction_row_facts(department="Engineering", currency="QAR", amount_gt=Decimal("10000")),
        matched_count=len(transaction_row_facts(department="Engineering", currency="QAR", amount_gt=Decimal("10000"))),
        disclosures=("not summed",),
        dataset_hints=("expense",),
    ),
    ("BQ-B-002", 0): lambda: _value(
        "BQ-B-002",
        methodology=_INVOICE + " payment_status Paid and invoice year 2026.",
        facts=invoice_facts(year=2026, status="Paid"),
        disclosures=_USD,
        dataset_hints=("invoice",),
    ),
    ("BQ-B-003", 0): lambda: _value(
        "BQ-B-003",
        methodology=_INVOICE + " Vendor equality Northwind and invoice year 2025. The source has no such rows.",
        facts=invoice_facts(year=2025, vendor="Northwind"),
        matched_count=0,
        dataset_hints=("invoice",),
    ),
    ("BQ-B-004", 0): lambda: _tx("BQ-B-004", year=2025, department="Engineering"),
    ("BQ-B-005", 0): lambda: _value(
        "BQ-B-005",
        methodology=_INVOICE + " Invoice year 2025. The source invoices are in 2026, so the total is empty.",
        facts=invoice_facts(year=2025),
        matched_count=0,
        dataset_hints=("invoice",),
    ),
    ("BQ-B-006", 0): lambda: _value(
        "BQ-B-006",
        kind="rows",
        methodology=_LEDGER + " Engineering, QAR, amount greater than 100000000. No row meets the threshold.",
        facts=(),
        matched_count=0,
        dataset_hints=("expense",),
    ),
    ("BQ-C-001", 0): lambda: _value(
        "BQ-C-001",
        methodology=_LEDGER + " Grouped by transaction_date quarter and currency.",
        facts=transaction_facts(grain="quarter"),
        disclosures=_SPLIT,
        dataset_hints=("expense",),
    ),
    ("BQ-C-004", 0): lambda: _value(
        "BQ-C-004",
        methodology=_LEDGER + " Grouped by department and currency, all years.",
        facts=transaction_facts(by_department=True),
        disclosures=_SPLIT,
        dataset_hints=("expense",),
    ),
    ("BQ-C-005", 0): lambda: _value(
        "BQ-C-005",
        methodology=_LEDGER + " Calendar 2025, grouped by quarter and currency.",
        facts=transaction_facts(year=2025, grain="quarter"),
        disclosures=_SPLIT,
        dataset_hints=("expense",),
    ),
    ("BQ-C-006", 0): lambda: _value(
        "BQ-C-006",
        methodology=_EMPLOYEES + " Grouped by department.",
        facts=employee_facts(by_department=True),
        dataset_hints=("employee",),
        allow_dataset_clarification=True,
    ),
    ("BQ-C-007", 0): lambda: _value(
        "BQ-C-007",
        kind="winners",
        methodology=_LEDGER + " 2025 department totals. The winner is chosen inside each currency. Currencies are not combined.",
        facts=winning_facts(transaction_facts(year=2025, by_department=True)),
        disclosures=_SPLIT,
        dataset_hints=("expense",),
    ),
    ("BQ-C-008", 0): lambda: _value(
        "BQ-C-008",
        methodology=_INVOICE + " Grouped by invoice_date month and currency.",
        facts=invoice_facts(grain="month"),
        disclosures=_USD,
        dataset_hints=("invoice",),
    ),
    ("BQ-C-009", 0): lambda: _value(
        "BQ-C-009",
        methodology=_LEDGER + " Calendar 2025, grouped by month and currency.",
        facts=transaction_facts(year=2025, grain="month"),
        disclosures=_SPLIT,
        dataset_hints=("expense",),
    ),
    ("BQ-D-001", 0): lambda: _ops("BQ-D-001"),
    ("BQ-D-002", 0): lambda: _tx("BQ-D-002"),
    ("BQ-D-003", 0): lambda: _value(
        "BQ-D-003",
        kind="rows",
        methodology="project_register.actual_expenditure listed per project. No currency column and no expenditure date.",
        facts=project_row_facts(),
        matched_count=len(project_row_facts()),
        disclosures=_NO_CURRENCY + ("not summed",),
        dataset_hints=("project",),
    ),
    ("BQ-D-005", 0): lambda: _ops("BQ-D-005", year=2024),
    ("BQ-D-006", 0): lambda: _tx("BQ-D-006", year=2024),
    ("BQ-E-001", 0): lambda: _comparison("BQ-E-001", year=2025),
    ("BQ-E-002", 0): lambda: _budget_quarter("BQ-E-002"),
    ("BQ-E-003", 0): lambda: _budget_annual("BQ-E-003"),
    ("BQ-E-005", 0): lambda: _comparison("BQ-E-005", year=2024),
    ("BQ-F-001", 0): lambda: _message(
        "BQ-F-001",
        "clarification_needed",
        "Project expenditure has no expenditure date. project start date must not be used.",
        ("expenditure date",),
    ),
    ("BQ-F-002", 0): lambda: _message(
        "BQ-F-002",
        "unsupported",
        "Invoice totals use invoice date. A payment date is not a substitute.",
        ("payment date",),
    ),
    ("BQ-F-004", 0): lambda: _message(
        "BQ-F-004",
        "unsupported",
        "Invoice totals in 2025 still use invoice date. Payment date is refused.",
        ("payment date",),
    ),
    ("BQ-F-005", 0): lambda: _message(
        "BQ-F-005",
        "clarification_needed",
        "Project expenditure by month has no expenditure date.",
        ("expenditure date",),
    ),
    ("BQ-G-001", 0): lambda: _message(
        "BQ-G-001",
        "clarification_needed",
        "Last quarter is a period, but the expenditure metric is ambiguous.",
        ("expenditure",),
    ),
    ("BQ-G-006", 0): lambda: _message(
        "BQ-G-006",
        "clarification_needed",
        "Engineering quarterly budget was asked in QAR. The budget file has no currency, so none is assumed.",
        ("currency",),
    ),
    ("BQ-H-001", 0): lambda: _tx("BQ-H-001", year=2025),
    ("BQ-H-001", 1): lambda: _value(
        "BQ-H-001",
        turn=1,
        methodology=_LEDGER + " Follow-up keeps 2025 and groups by quarter and currency.",
        facts=transaction_facts(year=2025, grain="quarter"),
        disclosures=_SPLIT,
        dataset_hints=("expense",),
    ),
    ("BQ-H-001", 2): lambda: _value(
        "BQ-H-001",
        turn=2,
        methodology=_LEDGER + " Follow-up keeps 2025 and quarter grouping and adds department Engineering.",
        facts=transaction_facts(year=2025, grain="quarter", department="Engineering"),
        disclosures=_SPLIT,
        dataset_hints=("expense",),
    ),
    ("BQ-H-002", 0): lambda: _value(
        "BQ-H-002",
        methodology=_INVOICE + " Grouped by month.",
        facts=invoice_facts(grain="month"),
        disclosures=_USD,
        dataset_hints=("invoice",),
    ),
    ("BQ-H-002", 1): lambda: _value(
        "BQ-H-002",
        turn=1,
        methodology=_INVOICE + " Follow-up keeps month grouping and adds payment_status Paid.",
        facts=invoice_facts(grain="month", status="Paid"),
        disclosures=_USD,
        dataset_hints=("invoice",),
    ),
    ("BQ-H-003", 0): lambda: _comparison("BQ-H-003", year=None),
    ("BQ-H-003", 1): lambda: _comparison("BQ-H-003", year=2025, turn=1),
    ("BQ-H-005", 0): lambda: _tx("BQ-H-005", year=2024),
    ("BQ-H-005", 1): lambda: _value(
        "BQ-H-005",
        turn=1,
        methodology=_LEDGER + " Follow-up keeps 2024 and groups by quarter and currency.",
        facts=transaction_facts(year=2024, grain="quarter"),
        disclosures=_SPLIT,
        dataset_hints=("expense",),
    ),
}
