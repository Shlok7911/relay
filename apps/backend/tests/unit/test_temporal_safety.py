"""A metric may use only a date role that means that metric."""

from datetime import date
from uuid import uuid4

import pytest

from relay.structured.parse import parse_csv_bytes
from relay.structured.profile import profile_sheet
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.plan import (
    AggregationSpec,
    ColumnSelection,
    DateRangeFilter,
    StructuredQueryPlan,
    TableRef,
)
from relay.structured.query.temporal import check_temporal_compatibility
from relay.structured.query.validate import PlanValidationError, validate_plan
from relay.structured.semantics import assign_role
from relay.structured.validate import validate_sheet


def _column(table_id, ordinal, name, *, inferred_type="string", role=None):
    return CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=ordinal,
        source_name=name,
        inferred_type=inferred_type,
        semantic_role=role,
        semantic_label=role,
        semantic_confidence=0.92 if role else None,
        semantic_origin="system" if role else "unresolved",
        validation_status="inferred" if role else "unresolved",
        null_count=0,
        distinct_count=4,
        duplicate_count=0,
    )


def _catalog(columns: list[CatalogColumn]) -> tuple[WorkspaceCatalog, CatalogTable]:
    table_id = columns[0].table_id
    table = CatalogTable(
        id=table_id,
        dataset_id=uuid4(),
        dataset_name="Ledger",
        version_id=uuid4(),
        version_number=2,
        filename="ledger.csv",
        name="Ledger",
        position=0,
        row_count=4,
        column_count=len(columns),
        blank_row_count=0,
        suggested_domain="expenses",
        domain_confidence=0.8,
        columns=tuple(columns),
    )
    return WorkspaceCatalog(tables=(table,)), table


def _check(question: str, columns: list[CatalogColumn], *, date_column: CatalogColumn | None, grain: str | None = None):
    catalog, table = _catalog(columns)
    group = []
    select = []
    ranges = []
    if date_column is not None:
        selection = ColumnSelection(
            table_id=table.id,
            column_id=date_column.id,
            alias="period",
            time_grain=grain,
        )
        group.append(selection)
        select.append(selection)
        if grain is None:
            ranges.append(
                DateRangeFilter(
                    table_id=table.id,
                    column_id=date_column.id,
                    start=date(2025, 2, 1),
                    end=date(2025, 2, 1),
                )
            )
    amount = next(column for column in columns if column.semantic_role == "amount")
    plan = StructuredQueryPlan(
        interpreted_intent=question,
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=select,
        aggregations=[
            AggregationSpec(function="sum", table_id=table.id, column_id=amount.id, alias="total_amount")
        ],
        date_ranges=ranges,
        group_by=group,
        limit=50,
    )
    validated = validate_plan(plan, catalog)
    check_temporal_compatibility(question, validated)
    return validated


def test_daily_expenditure_accepts_a_transaction_date():
    table_id = uuid4()
    amount = _column(table_id, 0, "amount", inferred_type="decimal", role="amount")
    spent_on = _column(table_id, 1, "transaction_date", inferred_type="date", role="transaction_date")
    validated = _check("What was our expenditure on 1 February 2025?", [amount, spent_on], date_column=spent_on)
    assert validated.temporal_columns_used[0][1].semantic_role == "transaction_date"


def test_daily_expenditure_rejects_a_project_start_date():
    table_id = uuid4()
    amount = _column(table_id, 0, "amount", inferred_type="decimal", role="amount")
    started = _column(table_id, 1, "project_start_date", inferred_type="date", role="project_start_date")
    with pytest.raises(PlanValidationError) as exc:
        _check("What was our expenditure on 1 February 2025?", [amount, started], date_column=started)
    assert exc.value.code == "incompatible_date_role"
    assert "project lifecycle" in exc.value.message
    assert "cannot be substituted" in exc.value.message


def test_expenditure_without_any_date_column_abstains():
    table_id = uuid4()
    amount = _column(table_id, 0, "amount", inferred_type="decimal", role="amount")
    with pytest.raises(PlanValidationError) as exc:
        _check("What was our expenditure on 1 February 2025?", [amount], date_column=None)
    assert exc.value.code == "missing_transaction_date"


def test_invoice_totals_use_invoice_date():
    table_id = uuid4()
    amount = _column(table_id, 0, "amount", inferred_type="decimal", role="amount")
    invoiced = _column(table_id, 1, "invoice_date", inferred_type="date", role="invoice_date")
    validated = _check("Invoice totals grouped by invoice date", [amount, invoiced], date_column=invoiced, grain="month")
    assert any(column.semantic_role == "invoice_date" for _table, column in validated.temporal_columns_used)


def test_payments_use_payment_date_and_not_invoice_date():
    table_id = uuid4()
    amount = _column(table_id, 0, "amount", inferred_type="decimal", role="amount")
    paid = _column(table_id, 1, "payment_date", inferred_type="date", role="payment_date")
    validated = _check("Payments grouped by payment date", [amount, paid], date_column=paid, grain="month")
    assert validated.temporal_columns_used[0][1].semantic_role == "payment_date"

    invoiced = _column(table_id, 1, "invoice_date", inferred_type="date", role="invoice_date")
    with pytest.raises(PlanValidationError) as exc:
        _check("Payments grouped by payment date", [amount, invoiced], date_column=invoiced, grain="month")
    assert exc.value.code == "incompatible_date_role"


def test_project_counts_use_project_start_date():
    table_id = uuid4()
    amount = _column(table_id, 0, "amount", inferred_type="decimal", role="amount")
    started = _column(table_id, 1, "project_start_date", inferred_type="date", role="project_start_date")
    validated = _check(
        "Project counts grouped by project start date",
        [amount, started],
        date_column=started,
        grain="year",
    )
    assert validated.group_by[0].spec.time_grain == "year"


def test_employee_counts_use_joining_date():
    table_id = uuid4()
    amount = _column(table_id, 0, "amount", inferred_type="decimal", role="amount")
    hired = _column(table_id, 1, "hire_date", inferred_type="date", role="hire_date")
    validated = _check(
        "Employee counts grouped by joining date",
        [amount, hired],
        date_column=hired,
        grain="year",
    )
    assert validated.temporal_columns_used[0][1].semantic_role == "hire_date"


def test_created_at_is_not_an_expenditure_date():
    table_id = uuid4()
    amount = _column(table_id, 0, "amount", inferred_type="decimal", role="amount")
    created = _column(table_id, 1, "created_at", inferred_type="datetime", role="created_at")
    with pytest.raises(PlanValidationError) as exc:
        _check("What was our expenditure in 2025?", [amount, created], date_column=created, grain="day")
    assert exc.value.code == "incompatible_date_role"


def test_time_grain_on_a_text_column_is_rejected():
    table_id = uuid4()
    amount = _column(table_id, 0, "amount", inferred_type="decimal", role="amount")
    catalog, table = _catalog([amount])
    plan = StructuredQueryPlan(
        interpreted_intent="counts",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=amount.id, alias="bucket", time_grain="quarter")],
        group_by=[ColumnSelection(table_id=table.id, column_id=amount.id, alias="bucket", time_grain="quarter")],
        limit=10,
    )
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(plan, catalog)
    assert exc.value.code == "invalid_time_grain"


def test_ambiguous_and_invalid_dates_are_still_reported_unchanged():
    ambiguous = parse_csv_bytes(b"transaction_date,amount\n01/02/2025,10\n03/04/2025,12\n", "expenses")
    profile = profile_sheet(ambiguous, 0)
    assignments = [
        assign_role(column.source_name, column.inferred_type, sheet_name=profile.name) for column in profile.columns
    ]
    issues = validate_sheet(list(profile.columns), assignments, sheet_name=profile.name)
    warning = next(issue for issue in issues if issue.code == "ambiguous_date_format")
    assert warning.severity == "warning"
    assert profile.columns[0].values == ("01/02/2025", "03/04/2025")

    invalid = parse_csv_bytes(b"transaction_date,amount\nnot-a-date,10\n,12\n", "expenses")
    invalid_profile = profile_sheet(invalid, 0)
    invalid_assignments = [
        assign_role(column.source_name, column.inferred_type, sheet_name=invalid_profile.name)
        for column in invalid_profile.columns
    ]
    invalid_issues = validate_sheet(
        list(invalid_profile.columns),
        invalid_assignments,
        sheet_name=invalid_profile.name,
    )
    bad = next(issue for issue in invalid_issues if issue.code == "invalid_date")
    assert bad.severity == "error"
    assert bad.source_value == "not-a-date"
    assert invalid_profile.columns[0].values[1] == ""
