"""Schema fixture for intent grading.

This catalog mirrors the Northstar column roles. It does not contain row values.
Numeric expectations come from ground_truth.py.
"""

from __future__ import annotations

from uuid import uuid4

from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog


def _column(table_id, name, inferred_type, role=None, ordinal=0):
    return CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=ordinal,
        source_name=name,
        inferred_type=inferred_type,
        semantic_role=role,
        semantic_label=None,
        semantic_confidence=0.9 if role else None,
        semantic_origin="system" if role else "unresolved",
        validation_status="inferred" if role else "unresolved",
        null_count=0,
        distinct_count=4,
        duplicate_count=1,
    )


def _table(name, specs, domain=None):
    table_id = uuid4()
    columns = tuple(
        _column(table_id, spec[0], spec[1], spec[2] if len(spec) > 2 else None, index)
        for index, spec in enumerate(specs)
    )
    return CatalogTable(
        id=table_id,
        dataset_id=uuid4(),
        dataset_name=name,
        version_id=uuid4(),
        version_number=1,
        filename=f"{name}.csv",
        name=name,
        position=0,
        row_count=10,
        column_count=len(columns),
        blank_row_count=0,
        suggested_domain=domain,
        domain_confidence=0.9 if domain else None,
        columns=columns,
    )


def northstar_schema() -> WorkspaceCatalog:
    ledger = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("department", "string", "department"),
            ("vendor_name", "string", "vendor_name"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
            ("project_id", "string", "project_id"),
        ],
        "expenses",
    )
    operating = _table(
        "financial_quarterly_summary",
        [
            ("fiscal_year", "integer", "budget_period"),
            ("fiscal_quarter", "string", None),
            ("operating_expenses_usd", "decimal", None),
        ],
    )
    projects = _table(
        "project_register",
        [
            ("project_name", "string", "project_name"),
            ("start_date", "date", "project_start_date"),
            ("actual_expenditure", "decimal", None),
            ("approved_budget", "decimal", None),
        ],
        "projects",
    )
    budgets = _table(
        "department_budgets_quarterly",
        [
            ("fiscal_year", "integer", "budget_period"),
            ("fiscal_quarter", "string", None),
            ("department", "string", "department"),
            ("annual_approved_budget", "decimal", None),
            ("quarterly_allocation", "decimal", None),
        ],
        "budgets",
    )
    invoices = _table(
        "invoices",
        [
            ("invoice_date", "date", "invoice_date"),
            ("due_date", "date", "due_date"),
            ("vendor_name", "string", "vendor_name"),
            ("payment_status", "string", None),
            ("total_amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        "invoices",
    )
    payments = _table(
        "payments",
        [
            ("payment_date", "date", "payment_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
    )
    employees = _table(
        "employees",
        [("hire_date", "date", "hire_date"), ("department", "string", "department")],
        "employees",
    )
    return WorkspaceCatalog(
        tables=(ledger, operating, projects, budgets, invoices, payments, employees)
    )
