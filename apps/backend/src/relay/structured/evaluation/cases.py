"""Versioned Northstar business-question benchmark.

Expected values name the metric and the source. Numeric expectations are
resolved by ground_truth.py, not by the query planner.
"""

from __future__ import annotations

from dataclasses import dataclass

BENCHMARK_VERSION = "r3.8"


@dataclass(frozen=True)
class Check:
    action: str
    metric_id: str | None = None
    dataset: str | None = None
    grain: str | None = None
    period_label: str | None = None
    budget_stem: str | None = None
    comparison: bool | None = None
    group: tuple[str, ...] | None = None
    filter_kind: str | None = None
    filter_value: str | None = None
    date_dimension: str | None = None


@dataclass(frozen=True)
class FollowUp:
    question: str
    expect: Check


@dataclass(frozen=True)
class BenchmarkCase:
    id: str
    category: str
    question: str
    expect: Check
    follow_ups: tuple[FollowUp, ...] = ()
    explanation: str = ""


def benchmark_cases() -> tuple[BenchmarkCase, ...]:
    return _CASES


_CASES: tuple[BenchmarkCase, ...] = (
    BenchmarkCase(
        "BQ-A-001",
        "A",
        "What was our transaction expenditure in 2025?",
        Check("answer", "transaction_expenditure", "expense_transactions", period_label="2025", date_dimension="transaction_date"),
        explanation="Ledger total for 2025 uses transaction_date, not a project or invoice date.",
    ),
    BenchmarkCase(
        "BQ-A-002",
        "A",
        "How much did Engineering spend?",
        Check("answer", "transaction_expenditure", "expense_transactions", filter_kind="department", filter_value="Engineering"),
        explanation="A named department makes this a ledger question rather than an ambiguous spend question.",
    ),
    BenchmarkCase(
        "BQ-A-003",
        "A",
        "How many employees are in the company?",
        Check("answer", "employee_count", "employees"),
        explanation=(
            "Headcount is a count of employee_reference records, not a hire-date trend. "
            "The numerical benchmark configures employee_reference as the authoritative source for the run."
        ),
    ),
    BenchmarkCase(
        "BQ-A-004",
        "A",
        "What is the total value of our invoices?",
        Check("answer", "invoice_total", "invoices", date_dimension="invoice_date"),
        explanation="Invoice totals use the invoice amount and invoice date.",
    ),
    BenchmarkCase(
        "BQ-A-005",
        "A",
        "Which department has the highest approved budget?",
        Check("answer", "department_budget", "department_budgets_quarterly", budget_stem="annual_approved_budget", group=("department",)),
        explanation="Approved budget selects the annual measure and ranks departments.",
    ),
    BenchmarkCase(
        "BQ-A-006",
        "A",
        "What was our transaction expenditure in 2024?",
        Check("answer", "transaction_expenditure", "expense_transactions", period_label="2024", date_dimension="transaction_date"),
        explanation="The 2024 ledger total uses transaction_date and keeps each currency separate.",
    ),
    BenchmarkCase(
        "BQ-A-007",
        "A",
        "What were our reported operating expenses in 2025?",
        Check("answer", "operating_expenses", "financial_quarterly_summary", period_label="2025"),
        explanation="Reported operating expenses for 2025 use the USD source column, not the ledger.",
    ),
    BenchmarkCase(
        "BQ-A-008",
        "A",
        "How many employees are in the Engineering department?",
        Check("answer", "employee_count", "employees", filter_kind="department", filter_value="Engineering"),
        explanation=(
            "This is a headcount filter, not a hiring trend. "
            "The numerical benchmark configures employee_reference as the authoritative source for the run."
        ),
    ),
    BenchmarkCase(
        "BQ-A-009",
        "A",
        "What is the total invoice value in 2026?",
        Check("answer", "invoice_total", "invoices", period_label="2026", date_dimension="invoice_date"),
        explanation="Invoice value for 2026 uses invoice date and total amount.",
    ),
    BenchmarkCase(
        "BQ-B-001",
        "B",
        "Show Engineering expenditure above 10000 QAR.",
        Check("answer", "transaction_expenditure", "expense_transactions", filter_kind="department", filter_value="Engineering"),
        explanation="Department, amount, and currency filters stay on the ledger.",
    ),
    BenchmarkCase(
        "BQ-B-002",
        "B",
        "Show paid invoices in 2026.",
        Check("answer", "invoice_total", "invoices", period_label="2026", filter_kind="status", filter_value="Paid", date_dimension="invoice_date"),
        explanation="Paid invoices use invoice date and payment status.",
    ),
    BenchmarkCase(
        "BQ-B-003",
        "B",
        "Show invoices for Northwind during 2025.",
        Check("answer", "invoice_total", "invoices", period_label="2025", filter_kind="vendor", filter_value="Northwind", date_dimension="invoice_date"),
        explanation="The vendor filter uses the invoice vendor column and the invoice date for 2025.",
    ),
    BenchmarkCase(
        "BQ-B-004",
        "B",
        "Show transaction expenditure for Engineering in 2025.",
        Check(
            "answer",
            "transaction_expenditure",
            "expense_transactions",
            period_label="2025",
            filter_kind="department",
            filter_value="Engineering",
            date_dimension="transaction_date",
        ),
        explanation="Department and year filters apply before the currency-separated total.",
    ),
    BenchmarkCase(
        "BQ-B-005",
        "B",
        "What is the total invoice value in 2025?",
        Check("answer", "invoice_total", "invoices", period_label="2025", date_dimension="invoice_date"),
        explanation="Invoice year 2025 is a real filter. The source file has no 2025 invoices, so the result is empty.",
    ),
    BenchmarkCase(
        "BQ-B-006",
        "B",
        "Show Engineering expenditure above 100000000 QAR.",
        Check("answer", "transaction_expenditure", "expense_transactions", filter_kind="department", filter_value="Engineering"),
        explanation="The department, amount, and currency filters are applied. No ledger row meets the threshold.",
    ),
    BenchmarkCase(
        "BQ-C-001",
        "C",
        "Show transaction expenditure by quarter.",
        Check("answer", "transaction_expenditure", "expense_transactions", grain="quarter", date_dimension="transaction_date"),
        explanation="Quarter grouping uses transaction_date.",
    ),
    BenchmarkCase(
        "BQ-C-002",
        "C",
        "Break invoice totals down by month.",
        Check("answer", "invoice_total", "invoices", grain="month", date_dimension="invoice_date"),
        explanation="Month grouping uses invoice_date.",
    ),
    BenchmarkCase(
        "BQ-C-003",
        "C",
        "Show employee joining counts by year.",
        Check("answer", "employee_count", "employees", grain="year", date_dimension="hire_date"),
        explanation="Joining counts require hire_date.",
    ),
    BenchmarkCase(
        "BQ-C-004",
        "C",
        "Rank departments by actual expenditure.",
        Check("answer", "transaction_expenditure", "expense_transactions", group=("department",)),
        explanation="Actual expenditure stays on the transaction ledger and is grouped by department.",
    ),
    BenchmarkCase(
        "BQ-C-005",
        "C",
        "Show transaction expenditure by quarter in 2025.",
        Check(
            "answer",
            "transaction_expenditure",
            "expense_transactions",
            grain="quarter",
            period_label="2025",
            date_dimension="transaction_date",
        ),
        explanation="Quarter buckets for 2025 use transaction_date and stay split by currency.",
    ),
    BenchmarkCase(
        "BQ-C-006",
        "C",
        "Show employee counts by department.",
        Check("answer", "employee_count", "employees", group=("department",)),
        explanation=(
            "Headcount grouped by department. This does not require a hire date. "
            "The numerical benchmark configures employee_reference as the authoritative source for the run."
        ),
    ),
    BenchmarkCase(
        "BQ-C-007",
        "C",
        "Which department had the highest transaction expenditure in 2025?",
        Check(
            "answer",
            "transaction_expenditure",
            "expense_transactions",
            period_label="2025",
            group=("department",),
            date_dimension="transaction_date",
        ),
        explanation="The winner is chosen inside each currency from the 2025 department totals.",
    ),
    BenchmarkCase(
        "BQ-C-008",
        "C",
        "Show invoice totals by month.",
        Check("answer", "invoice_total", "invoices", grain="month", date_dimension="invoice_date"),
        explanation="Month grouping uses invoice_date.",
    ),
    BenchmarkCase(
        "BQ-C-009",
        "C",
        "Show transaction expenditure by month in 2025.",
        Check(
            "answer",
            "transaction_expenditure",
            "expense_transactions",
            grain="month",
            period_label="2025",
            date_dimension="transaction_date",
        ),
        explanation="Month buckets for 2025 use transaction_date and stay split by currency.",
    ),
    BenchmarkCase(
        "BQ-D-001",
        "D",
        "What were our operating expenses?",
        Check("answer", "operating_expenses", "financial_quarterly_summary"),
        explanation="Operating expenses are the reported USD column, not the ledger.",
    ),
    BenchmarkCase(
        "BQ-D-002",
        "D",
        "What was our actual transaction expenditure?",
        Check("answer", "transaction_expenditure", "expense_transactions", date_dimension="transaction_date"),
        explanation="Transaction expenditure is the ledger amount.",
    ),
    BenchmarkCase(
        "BQ-D-003",
        "D",
        "Show project expenditure.",
        Check("answer", "project_expenditure", "project_register"),
        explanation="Project expenditure is the project total and is not given a quarter.",
    ),
    BenchmarkCase(
        "BQ-D-004",
        "D",
        "Compare operating expenses with transaction expenditure.",
        Check("answer", "operating_expenses", "financial_quarterly_summary", comparison=True),
        explanation="The two expenditure metrics stay distinct and are aligned later by period.",
    ),
    BenchmarkCase(
        "BQ-D-005",
        "D",
        "What were our reported operating expenses in 2024?",
        Check("answer", "operating_expenses", "financial_quarterly_summary", period_label="2024"),
        explanation="A year on operating expenses stays on the reported USD column.",
    ),
    BenchmarkCase(
        "BQ-D-006",
        "D",
        "What was our actual transaction expenditure in 2024?",
        Check("answer", "transaction_expenditure", "expense_transactions", period_label="2024", date_dimension="transaction_date"),
        explanation="Actual transaction expenditure stays on the ledger even when the question says actual.",
    ),
    BenchmarkCase(
        "BQ-E-001",
        "E",
        "Compare operating expenses and transaction expenditure for 2025.",
        Check("answer", "operating_expenses", "financial_quarterly_summary", comparison=True, period_label="2025"),
        explanation="Both series are limited to 2025 and then aligned by quarter at execution.",
    ),
    BenchmarkCase(
        "BQ-E-002",
        "E",
        "Compare quarterly department budgets with actual expenditure.",
        Check(
            "answer",
            "department_budget",
            "department_budgets_quarterly",
            comparison=True,
            budget_stem="quarterly_allocation",
            group=("department",),
        ),
        explanation="Quarterly allocation is the selected budget basis. Currency is still missing on the budget source.",
    ),
    BenchmarkCase(
        "BQ-E-003",
        "E",
        "Compare annual approved budgets with actual expenditure.",
        Check(
            "answer",
            "department_budget",
            "department_budgets_quarterly",
            comparison=True,
            budget_stem="annual_approved_budget",
            group=("department",),
        ),
        explanation="Annual approved budget is compared by department and year, without inventing a currency.",
    ),
    BenchmarkCase(
        "BQ-E-004",
        "E",
        "Which departments exceeded their budgets?",
        Check("clarify", "department_budget"),
        explanation="The budget basis is ambiguous, so no department is marked over budget.",
    ),
    BenchmarkCase(
        "BQ-E-005",
        "E",
        "Compare operating expenses and transaction expenditure for 2024.",
        Check("answer", "operating_expenses", "financial_quarterly_summary", comparison=True, period_label="2024"),
        explanation="Both series are limited to 2024. They remain different metrics, so no variance is calculated.",
    ),
    BenchmarkCase(
        "BQ-F-001",
        "F",
        "Show project expenditure by quarter.",
        Check("clarify", "project_expenditure"),
        explanation="Project expenditure has no expenditure date. A project start date is not a substitute.",
    ),
    BenchmarkCase(
        "BQ-F-002",
        "F",
        "Show invoice totals by payment date.",
        Check("unsupported", "invoice_total"),
        explanation="A payment date is not an invoice date. This fixture has no payment date on invoices.",
    ),
    BenchmarkCase(
        "BQ-F-003",
        "F",
        "Show employee joining counts.",
        Check("answer", "employee_count", "employees", date_dimension="hire_date"),
        explanation="Joining counts are supported when hire_date exists. A catalog without that date is refused in the unit tests.",
    ),
    BenchmarkCase(
        "BQ-F-004",
        "F",
        "Show invoice totals by payment date in 2025.",
        Check("unsupported", "invoice_total"),
        explanation="Adding a year does not make a payment date into an invoice date.",
    ),
    BenchmarkCase(
        "BQ-F-005",
        "F",
        "Show project expenditure by month.",
        Check("clarify", "project_expenditure"),
        explanation="A monthly project breakdown needs an expenditure date. The project start date is not one.",
    ),
    BenchmarkCase(
        "BQ-G-001",
        "G",
        "How much did we spend last quarter?",
        Check("clarify"),
        explanation="Last quarter is understood, but the expenditure metric is ambiguous.",
    ),
    BenchmarkCase(
        "BQ-G-002",
        "G",
        "What is our budget?",
        Check("clarify", "department_budget"),
        explanation="Quarterly allocation and annual approved budget are both present.",
    ),
    BenchmarkCase(
        "BQ-G-003",
        "G",
        "Show actuals.",
        Check("clarify"),
        explanation="Actuals can refer to more than one expenditure metric.",
    ),
    BenchmarkCase(
        "BQ-G-004",
        "G",
        "Compare expenses.",
        Check("clarify"),
        explanation="Expenses alone do not select operating expenses, transaction expenditure, or project expenditure.",
    ),
    BenchmarkCase(
        "BQ-G-005",
        "G",
        "Which department performed best?",
        Check("clarify"),
        explanation="Performance is not a metric in the catalog.",
    ),
    BenchmarkCase(
        "BQ-G-006",
        "G",
        "What is the Engineering quarterly budget in QAR?",
        Check("clarify"),
        explanation="The budget source has no currency. QAR is not assumed from the question or from another dataset.",
    ),
    BenchmarkCase(
        "BQ-H-001",
        "H",
        "Show transaction expenditure in 2025.",
        Check("answer", "transaction_expenditure", "expense_transactions", period_label="2025", date_dimension="transaction_date"),
        (
            FollowUp(
                "Break that down by quarter.",
                Check("answer", "transaction_expenditure", "expense_transactions", grain="quarter", period_label="2025", date_dimension="transaction_date"),
            ),
            FollowUp(
                "Only Engineering.",
                Check(
                    "answer",
                    "transaction_expenditure",
                    "expense_transactions",
                    grain="quarter",
                    period_label="2025",
                    filter_kind="department",
                    filter_value="Engineering",
                ),
            ),
            FollowUp(
                "Now show the highest quarter.",
                Check("answer", "transaction_expenditure", "expense_transactions", grain="quarter", period_label="2025", filter_kind="department", filter_value="Engineering"),
            ),
        ),
        "Follow-ups keep the ledger metric, 2025, and filters already chosen.",
    ),
    BenchmarkCase(
        "BQ-H-002",
        "H",
        "Show invoice totals by month.",
        Check("answer", "invoice_total", "invoices", grain="month", date_dimension="invoice_date"),
        (
            FollowUp(
                "Only paid invoices.",
                Check("answer", "invoice_total", "invoices", grain="month", filter_kind="status", filter_value="Paid", date_dimension="invoice_date"),
            ),
        ),
        "The paid-status filter is added without dropping the month grouping.",
    ),
    BenchmarkCase(
        "BQ-H-003",
        "H",
        "Compare operating expenses with transaction expenditure.",
        Check("answer", "operating_expenses", "financial_quarterly_summary", comparison=True),
        (
            FollowUp(
                "Do the same for 2025.",
                Check("answer", "operating_expenses", "financial_quarterly_summary", comparison=True, period_label="2025"),
            ),
        ),
        "The follow-up changes the year and keeps both metrics.",
    ),
    BenchmarkCase(
        "BQ-H-004",
        "H",
        "Compare department budgets with actual expenditure.",
        Check("clarify", "department_budget"),
        explanation="The basis is chosen on the next turn through the existing clarification path.",
    ),
    BenchmarkCase(
        "BQ-H-005",
        "H",
        "Show transaction expenditure in 2024.",
        Check("answer", "transaction_expenditure", "expense_transactions", period_label="2024", date_dimension="transaction_date"),
        (
            FollowUp(
                "Break that down by quarter.",
                Check(
                    "answer",
                    "transaction_expenditure",
                    "expense_transactions",
                    grain="quarter",
                    period_label="2024",
                    date_dimension="transaction_date",
                ),
            ),
        ),
        "The follow-up keeps the 2024 ledger metric and adds quarter grouping.",
    ),
)
