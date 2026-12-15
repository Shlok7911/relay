"""PostgreSQL execution tests for the R3.2 structured query engine.

Uses deterministic query plans directly against the isolated per-test Postgres
schema so every casting, currency, date, join, isolation, timeout, and
read-only invariant is verified on the real database without external LLMs.
"""

from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert, select, text
from sqlalchemy.exc import DBAPIError

from relay.models.structured import (
    StructuredColumn,
    StructuredDataset,
    StructuredDatasetVersion,
    StructuredRecord,
    StructuredTable,
)
from relay.models.tables import Workspace
from relay.structured.pipeline import upload_dataset, upload_version
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.query.executor import (
    QueryExecutionError,
    execute_readonly_select,
    execute_validated_plan,
    readonly_transaction,
)
from relay.structured.query.plan import (
    AggregationSpec,
    ColumnSelection,
    DateRangeFilter,
    FilterCondition,
    FilterGroup,
    FilterSubGroup,
    JoinSpec,
    SortSpec,
    StructuredQueryPlan,
    TableRef,
)
from relay.structured.query.validate import PlanValidationError, validate_plan


def _workspace(session, name: str) -> Workspace:
    slug = f"{name.lower().replace(' ', '-')}-{uuid4().hex[:8]}"
    ws = Workspace(name=name, slug=slug)
    session.add(ws)
    session.commit()
    return ws


def _upload(session, workspace_id, filename: str, csv_text: str, temp_dir):
    dataset, version = upload_dataset(
        session,
        workspace_id,
        filename,
        csv_text.encode("utf-8"),
        max_bytes=5 * 1024 * 1024,
        temp_root=temp_dir,
    )
    session.commit()
    return dataset, version


def _col(table, source_name: str):
    for col in table.columns:
        if col.source_name == source_name:
            return col
    raise AssertionError(f"Column {source_name} not found on {table.name}")


def test_numeric_aggregation_date_filter_and_currency_filter(session, temp_dir):
    ws = _workspace(session, "Finance Q4")
    _upload(
        session,
        ws.id,
        "expenses.csv",
        (
            "expense_id,department,expense_date,amount,currency\n"
            "E-1,Engineering,2025-10-15,1,200.50,QAR\n"
            "E-2,Finance,2025-11-20,800,QAR\n"
            "E-3,Engineering,2025-12-05,(200.50),QAR\n"
            "E-4,Engineering,2026-01-10,5000,QAR\n"
            "E-5,Finance,2025-11-01,999,EUR\n"
        ).replace("1,200.50", '"1,200.50"'),
        temp_dir,
    )

    catalog = load_workspace_catalog(session, ws.id)
    assert len(catalog.tables) == 1
    table = catalog.tables[0]

    plan = StructuredQueryPlan(
        interpreted_intent="Total, average, min, max QAR expenditure during Q4 2025",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        aggregations=[
            AggregationSpec(function="sum", table_id=table.id, column_id=_col(table, "amount").id, alias="total_qar"),
            AggregationSpec(function="avg", table_id=table.id, column_id=_col(table, "amount").id, alias="avg_qar"),
            AggregationSpec(function="min", table_id=table.id, column_id=_col(table, "amount").id, alias="min_qar"),
            AggregationSpec(function="max", table_id=table.id, column_id=_col(table, "amount").id, alias="max_qar"),
            AggregationSpec(function="count", table_id=table.id, column_id=None, alias="row_count"),
        ],
        filters=FilterGroup(
            logic="and",
            conditions=[
                FilterCondition(table_id=table.id, column_id=_col(table, "currency").id, operator="eq", value="QAR"),
            ],
        ),
        date_ranges=[
            DateRangeFilter(
                table_id=table.id,
                column_id=_col(table, "expense_date").id,
                start=date(2025, 10, 1),
                end=date(2025, 12, 31),
            )
        ],
    )

    validated = validate_plan(plan, catalog)
    result = execute_validated_plan(session, ws.id, validated)

    assert result.matched_record_count == 3
    assert len(result.rows) == 1
    row = result.rows[0]
    assert row["total_qar"] == 1800  # 1200.50 + 800 - 200.50
    assert row["avg_qar"] == 600
    assert row["min_qar"] == -200.5
    assert row["max_qar"] == 1200.5
    assert row["row_count"] == 3
    assert result.exclusions.total_invalid == 0


def test_grouping_sorting_nested_and_or_filters_and_null_handling(session, temp_dir):
    ws = _workspace(session, "Dept Grouping")
    _upload(
        session,
        ws.id,
        "expenses.csv",
        (
            "expense_id,department,category,expense_date,amount,currency\n"
            "E-1,Engineering,Cloud,2025-10-01,500,QAR\n"
            "E-2,Engineering,Hardware,2025-11-01,1500,QAR\n"
            "E-3,Finance,Audit,2025-10-15,900,QAR\n"
            "E-4,Operations,,2025-12-01,300,QAR\n"
            "E-5,Marketing,Events,2025-12-10,400,QAR\n"
        ),
        temp_dir,
    )
    catalog = load_workspace_catalog(session, ws.id)
    table = catalog.tables[0]

    # (department starts_with 'Eng' OR department == 'Finance') AND category is_not_null
    plan = StructuredQueryPlan(
        interpreted_intent="Total expenditure by department for Engineering and Finance with category present",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=_col(table, "department").id, alias="department")],
        aggregations=[
            AggregationSpec(function="sum", table_id=table.id, column_id=_col(table, "amount").id, alias="total_spend"),
            AggregationSpec(function="count", table_id=table.id, column_id=None, alias="count"),
        ],
        filters=FilterGroup(
            logic="and",
            conditions=[
                FilterCondition(table_id=table.id, column_id=_col(table, "category").id, operator="is_not_null"),
            ],
            groups=[
                FilterSubGroup(
                    logic="or",
                    conditions=[
                        FilterCondition(table_id=table.id, column_id=_col(table, "department").id, operator="starts_with", value="Eng"),
                        FilterCondition(table_id=table.id, column_id=_col(table, "department").id, operator="eq", value="Finance"),
                    ],
                )
            ],
        ),
        group_by=[ColumnSelection(table_id=table.id, column_id=_col(table, "department").id, alias="department")],
        sort=[SortSpec(target="total_spend", direction="desc")],
    )

    result = execute_validated_plan(session, ws.id, validate_plan(plan, catalog))
    assert result.rows == (
        {"department": "Engineering", "total_spend": 2000, "count": 2},
        {"department": "Finance", "total_spend": 900, "count": 1},
    )

    # Verify is_null finds the missing category row
    null_plan = StructuredQueryPlan(
        interpreted_intent="Find expenses with missing category",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=_col(table, "expense_id").id, alias="expense_id")],
        filters=FilterGroup(
            logic="and",
            conditions=[FilterCondition(table_id=table.id, column_id=_col(table, "category").id, operator="is_null")],
        ),
    )
    null_result = execute_validated_plan(session, ws.id, validate_plan(null_plan, catalog))
    assert null_result.rows == ({"expense_id": "E-4"},)


def test_mixed_currencies_blocked_and_grouping_by_currency_allowed(session, temp_dir):
    ws = _workspace(session, "Mixed Currency")
    _upload(
        session,
        ws.id,
        "invoices.csv",
        (
            "invoice_number,vendor_name,invoice_date,amount,currency\n"
            "INV-1,Helix,2026-01-01,1000,QAR\n"
            "INV-2,Helix,2026-01-02,500,EUR\n"
            "INV-3,Acme,2026-01-03,250,QAR\n"
        ),
        temp_dir,
    )
    catalog = load_workspace_catalog(session, ws.id)
    table = catalog.tables[0]

    # Summing without filtering or grouping by currency MUST fail with mixed_currencies.
    unsafe_plan = StructuredQueryPlan(
        interpreted_intent="Sum all invoices regardless of currency",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=_col(table, "amount").id, alias="total")],
    )
    with pytest.raises(QueryExecutionError) as exc:
        execute_validated_plan(session, ws.id, validate_plan(unsafe_plan, catalog))
    assert exc.value.code == "mixed_currencies"
    assert exc.value.clarification is True
    assert "EUR" in exc.value.message and "QAR" in exc.value.message

    # Grouping by currency MUST succeed and report each currency separately.
    grouped_plan = StructuredQueryPlan(
        interpreted_intent="Sum invoices grouped by currency",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=_col(table, "currency").id, alias="currency")],
        aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=_col(table, "amount").id, alias="total")],
        group_by=[ColumnSelection(table_id=table.id, column_id=_col(table, "currency").id, alias="currency")],
        sort=[SortSpec(target="currency", direction="asc")],
    )
    grouped = execute_validated_plan(session, ws.id, validate_plan(grouped_plan, catalog))
    assert grouped.rows == (
        {"currency": "EUR", "total": 500},
        {"currency": "QAR", "total": 1250},
    )


def test_ambiguous_dollar_symbol_and_conflicting_currency_are_blocked(session, temp_dir):
    ws = _workspace(session, "Currency Symbols")
    # Table with NO currency column and "$" amounts -> ambiguous (NOT silently USD!)
    _upload(
        session,
        ws.id,
        "dollar_expenses.csv",
        (
            "expense_id,expense_date,amount\n"
            "X-1,2026-01-10,$100\n"
            "X-2,2026-01-11,$200\n"
        ),
        temp_dir,
    )
    catalog = load_workspace_catalog(session, ws.id)
    table = catalog.tables[0]
    plan = StructuredQueryPlan(
        interpreted_intent="Total expenses",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=_col(table, "amount").id, alias="total")],
    )
    with pytest.raises(QueryExecutionError) as exc:
        execute_validated_plan(session, ws.id, validate_plan(plan, catalog))
    assert exc.value.code == "ambiguous_currency"

    # Table where embedded symbol conflicts with explicit currency column ($ vs EUR)
    # Build directly as a ready table so we verify the executor's conflict detector directly.
    ws2 = _workspace(session, "Currency Conflict")
    _upload(
        session,
        ws2.id,
        "clean.csv",
        "expense_id,expense_date,amount,currency\nX-1,2026-01-10,100,EUR\n",
        temp_dir,
    )
    # Update one stored JSONB cell in test fixture to simulate "$" + "EUR" conflict
    rec = session.scalar(select(StructuredRecord).where(StructuredRecord.workspace_id == ws2.id))
    rec.source_values = ["X-1", "2026-01-10", "$100", "EUR"]
    session.commit()

    cat2 = load_workspace_catalog(session, ws2.id)
    t2 = cat2.tables[0]
    plan2 = StructuredQueryPlan(
        interpreted_intent="Total EUR expenses",
        source=TableRef(dataset_id=t2.dataset_id, table_id=t2.id),
        aggregations=[AggregationSpec(function="sum", table_id=t2.id, column_id=_col(t2, "amount").id, alias="total")],
        filters=FilterGroup(
            logic="and",
            conditions=[FilterCondition(table_id=t2.id, column_id=_col(t2, "currency").id, operator="eq", value="EUR")],
        ),
    )
    with pytest.raises(QueryExecutionError) as exc2:
        execute_validated_plan(session, ws2.id, validate_plan(plan2, cat2))
    assert exc2.value.code == "conflicting_currency"


def test_missing_currency_on_some_rows_is_detected_and_blocked(session, temp_dir):
    ws = _workspace(session, "Missing Currency")
    _upload(
        session,
        ws.id,
        "expenses.csv",
        (
            "expense_id,expense_date,amount,currency\n"
            "X-1,2026-01-10,100,QAR\n"
            "X-2,2026-01-11,250,\n"
        ),
        temp_dir,
    )
    catalog = load_workspace_catalog(session, ws.id)
    table = catalog.tables[0]
    plan = StructuredQueryPlan(
        interpreted_intent="Total expenses",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=_col(table, "amount").id, alias="total")],
    )
    with pytest.raises(QueryExecutionError) as exc:
        execute_validated_plan(session, ws.id, validate_plan(plan, catalog))
    assert exc.value.code == "missing_currency"


def test_invalid_numbers_and_formula_cells_are_excluded_not_zeroed_and_source_is_untouched(session, temp_dir):
    ws = _workspace(session, "Dirty Numerics")
    # Upload clean numeric sheet first so status='ready', then inject dirty/formula cells
    # directly into stored records to verify executor casting, exclusion counts, and immutability.
    _upload(
        session,
        ws.id,
        "metrics.csv",
        (
            "item_code,qty\n"
            "A,10\n"
            "B,20\n"
            "C,30\n"
            "D,40\n"
        ),
        temp_dir,
    )
    records = list(
        session.scalars(
            select(StructuredRecord)
            .where(StructuredRecord.workspace_id == ws.id)
            .order_by(StructuredRecord.row_index.asc())
        ).all()
    )
    records[2].source_values = ["C", "not-a-number"]
    records[3].source_values = ["D", "=A1+B1"]
    session.commit()

    catalog = load_workspace_catalog(session, ws.id)
    table = catalog.tables[0]
    plan = StructuredQueryPlan(
        interpreted_intent="Sum and average qty",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        aggregations=[
            AggregationSpec(function="sum", table_id=table.id, column_id=_col(table, "qty").id, alias="total_qty"),
            AggregationSpec(function="avg", table_id=table.id, column_id=_col(table, "qty").id, alias="avg_qty"),
            AggregationSpec(function="count", table_id=table.id, column_id=_col(table, "qty").id, alias="valid_qty_count"),
            AggregationSpec(function="count", table_id=table.id, column_id=None, alias="total_rows"),
        ],
    )
    result = execute_validated_plan(session, ws.id, validate_plan(plan, catalog))
    row = result.rows[0]
    # Only 10 and 20 are valid: AVG must be 15 (NOT 7.5 if bad values became 0!)
    assert row["total_qty"] == 30
    assert row["avg_qty"] == 15
    assert row["valid_qty_count"] == 2
    assert row["total_rows"] == 4
    assert result.exclusions.invalid_numeric == 1
    assert result.exclusions.formula_cells == 1
    assert any("invalid numeric" in warning for warning in result.warnings)
    assert any("formula" in warning for warning in result.warnings)

    # Confirm original source_values were never modified
    refreshed = list(
        session.scalars(
            select(StructuredRecord)
            .where(StructuredRecord.workspace_id == ws.id)
            .order_by(StructuredRecord.row_index.asc())
        ).all()
    )
    assert refreshed[2].source_values == ["C", "not-a-number"]
    assert refreshed[3].source_values == ["D", "=A1+B1"]


def test_ambiguous_dates_require_clarification_and_respect_explicit_date_order(session, temp_dir):
    ws = _workspace(session, "Ambiguous Dates")
    _upload(
        session,
        ws.id,
        "invoices.csv",
        (
            "invoice_number,invoice_date,amount,currency\n"
            "INV-1,01/02/2026,100,QAR\n"
            "INV-2,05/03/2026,200,QAR\n"
        ),
        temp_dir,
    )
    catalog = load_workspace_catalog(session, ws.id)
    table = catalog.tables[0]

    base_plan = StructuredQueryPlan(
        interpreted_intent="Invoices in February 2026",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=_col(table, "invoice_number").id, alias="invoice_number")],
        date_ranges=[
            DateRangeFilter(
                table_id=table.id,
                column_id=_col(table, "invoice_date").id,
                start=date(2026, 2, 1),
                end=date(2026, 2, 28),
            )
        ],
    )

    with pytest.raises(PlanValidationError) as exc:
        validate_plan(base_plan, catalog)
    assert exc.value.code == "ambiguous_date_format"
    assert exc.value.clarification is True

    # Under DMY, 01/02/2026 is Feb 1 -> matches INV-1
    dmy_res = execute_validated_plan(
        session, ws.id, validate_plan(base_plan.model_copy(update={"date_order": "dmy"}), catalog)
    )
    assert dmy_res.rows == ({"invoice_number": "INV-1"},)

    # Under MDY, 01/02/2026 is Jan 2 and 05/03/2026 is May 3 -> 0 matches in Feb
    mdy_res = execute_validated_plan(
        session, ws.id, validate_plan(base_plan.model_copy(update={"date_order": "mdy"}), catalog)
    )
    assert mdy_res.rows == ()


def test_safe_join_succeeds_and_dynamic_trimmed_fanout_is_blocked(session, temp_dir):
    ws = _workspace(session, "Safe Join")
    _upload(
        session,
        ws.id,
        "vendors.csv",
        (
            "vendor_id,vendor_name\n"
            "V-1,Helix Supplies\n"
            "V-2,Acme Facilities\n"
        ),
        temp_dir,
    )
    _upload(
        session,
        ws.id,
        "invoices.csv",
        (
            "invoice_number,vendor_id,invoice_date,amount,currency\n"
            "INV-1,V-1,2026-01-10,1000,QAR\n"
            "INV-2,V-2,2026-01-20,750,QAR\n"
        ),
        temp_dir,
    )
    # Add a third invoice row referencing V-1 so we exercise a genuine many_to_one join
    inv_table_row = session.scalar(
        select(StructuredTable).where(
            StructuredTable.workspace_id == ws.id,
            StructuredTable.name == "invoices",
        )
    )
    session.add(
        StructuredRecord(
            table_id=inv_table_row.id,
            workspace_id=ws.id,
            row_index=2,
            source_values=["INV-3", "V-1", "2026-01-15", "500", "QAR"],
        )
    )
    inv_vid_col = session.scalar(
        select(StructuredColumn).where(
            StructuredColumn.table_id == inv_table_row.id,
            StructuredColumn.source_name == "vendor_id",
        )
    )
    inv_vid_col.duplicate_count = 1
    inv_table_row.row_count = 3
    session.commit()

    from relay.structured.relationships.discover import discover_relationships
    from relay.structured.relationships.store import approve_relationship

    found = discover_relationships(session, ws.id)
    vendor_rel = next(
        row
        for row in found
        if row.cardinality in {"many_to_one", "one_to_one"}
        and row.fan_out_risk != "unsafe"
        and "vendor" in (row.evidence or {}).get("source_column", "") + (row.evidence or {}).get("target_column", "")
    )
    approve_relationship(session, ws.id, vendor_rel.id)
    session.commit()

    catalog = load_workspace_catalog(session, ws.id)
    invoices = next(t for t in catalog.tables if t.name == "invoices")
    vendors = next(t for t in catalog.tables if t.name == "vendors")

    plan = StructuredQueryPlan(
        interpreted_intent="Total QAR invoice amount by vendor name",
        source=TableRef(dataset_id=invoices.dataset_id, table_id=invoices.id),
        joins=[
            JoinSpec(
                left_table_id=invoices.id,
                left_column_id=_col(invoices, "vendor_id").id,
                right_dataset_id=vendors.dataset_id,
                right_table_id=vendors.id,
                right_column_id=_col(vendors, "vendor_id").id,
                join_type="left",
            )
        ],
        select=[ColumnSelection(table_id=vendors.id, column_id=_col(vendors, "vendor_name").id, alias="vendor")],
        aggregations=[
            AggregationSpec(function="sum", table_id=invoices.id, column_id=_col(invoices, "amount").id, alias="total")
        ],
        filters=FilterGroup(
            logic="and",
            conditions=[FilterCondition(table_id=invoices.id, column_id=_col(invoices, "currency").id, operator="eq", value="QAR")],
        ),
        group_by=[ColumnSelection(table_id=vendors.id, column_id=_col(vendors, "vendor_name").id, alias="vendor")],
        sort=[SortSpec(target="total", direction="desc")],
    )

    validated = validate_plan(plan, catalog)
    result = execute_validated_plan(session, ws.id, validated)
    assert result.rows == (
        {"vendor": "Helix Supplies", "total": 1500},
        {"vendor": "Acme Facilities", "total": 750},
    )

    # Now simulate whitespace-only key duplication on Vendors ("V-1" and " V-1 ")
    # which static exact-string duplicate_count missed, proving dynamic fan-out detection!
    vendor_records = list(
        session.scalars(
            select(StructuredRecord)
            .where(StructuredRecord.workspace_id == ws.id, StructuredRecord.table_id == vendors.id)
            .order_by(StructuredRecord.row_index.asc())
        ).all()
    )
    vendor_records[1].source_values = [" V-1 ", "Duplicate Helix"]
    session.commit()

    with pytest.raises(QueryExecutionError) as exc:
        execute_validated_plan(session, ws.id, validated)
    assert exc.value.code == "unsafe_join_fanout"
    assert "fan-out" in exc.value.message


def test_current_version_selection_and_failed_v2_never_falls_back_to_v1(session, temp_dir):
    ws = _workspace(session, "Versioning")
    ds, v1 = _upload(
        session,
        ws.id,
        "supplies.csv",
        "item_code,qty\nA,10\nB,20\n",
        temp_dir,
    )
    assert v1.status == "ready"

    # Upload a newer valid v2 -> catalog must expose ONLY v2
    _ds, v2 = upload_version(
        session,
        ws.id,
        ds.id,
        "supplies_v2.csv",
        b"item_code,qty\nA,99\n",
        max_bytes=5 * 1024 * 1024,
        temp_root=temp_dir,
    )
    session.commit()
    assert v2.status == "ready"
    cat_v2 = load_workspace_catalog(session, ws.id)
    assert len(cat_v2.tables) == 1
    assert cat_v2.tables[0].version_id == v2.id
    assert cat_v2.tables[0].version_number == 2

    # Now upload a FAILING v3 -> catalog must NOT fall back to v2 and must explain v3 failed!
    _ds, v3 = upload_version(
        session,
        ws.id,
        ds.id,
        "supplies_v3.csv",
        b"employee_id,employee_name,hire_date\nE-1,,not-a-date\n",
        max_bytes=5 * 1024 * 1024,
        temp_root=temp_dir,
    )
    session.commit()
    assert v3.status == "failed"

    cat_v3 = load_workspace_catalog(session, ws.id)
    assert cat_v3.tables == ()
    assert len(cat_v3.dataset_statuses) == 1
    status = cat_v3.dataset_statuses[0]
    assert status.availability == "failed"
    assert status.version_number == 3
    assert "does not silently fall back" in status.reason


def test_workspace_isolation_and_query_limits(session, temp_dir):
    ws_a = _workspace(session, "Workspace A")
    ws_b = _workspace(session, "Workspace B")
    _upload(session, ws_a.id, "items_a.csv", "item_code,qty\nA-1,1\nA-2,2\nA-3,3\nA-4,4\nA-5,5\n", temp_dir)
    _upload(session, ws_b.id, "items_b.csv", "item_code,qty\nB-1,999\n", temp_dir)

    cat_a = load_workspace_catalog(session, ws_a.id)
    cat_b = load_workspace_catalog(session, ws_b.id)
    assert len(cat_a.tables) == 1 and cat_a.tables[0].name == "items_a"
    assert len(cat_b.tables) == 1 and cat_b.tables[0].name == "items_b"

    # Workspace A cannot validate a plan pointing to Workspace B's table
    table_b = cat_b.tables[0]
    cross_plan = StructuredQueryPlan(
        interpreted_intent="Cross workspace peek",
        source=TableRef(dataset_id=table_b.dataset_id, table_id=table_b.id),
        select=[ColumnSelection(table_id=table_b.id, column_id=_col(table_b, "item_code").id)],
    )
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(cross_plan, cat_a)
    assert exc.value.code == "table_not_found"

    # Even if someone bypassed validation and passed validated_b to execute under ws_a,
    # SQL workspace_id predicate returns 0 rows (never leaks Workspace B's data!).
    validated_b = validate_plan(cross_plan, cat_b)
    leaked = execute_validated_plan(session, ws_a.id, validated_b)
    assert leaked.rows == ()
    assert leaked.matched_record_count == 0

    # Verify limit & truncation on Workspace A
    table_a = cat_a.tables[0]
    limited_plan = StructuredQueryPlan(
        interpreted_intent="First 2 items",
        source=TableRef(dataset_id=table_a.dataset_id, table_id=table_a.id),
        select=[ColumnSelection(table_id=table_a.id, column_id=_col(table_a, "item_code").id, alias="item_code")],
        limit=2,
    )
    limited = execute_validated_plan(session, ws_a.id, validate_plan(limited_plan, cat_a))
    assert len(limited.rows) == 2
    assert limited.total_row_count == 5
    assert limited.truncated is True


def test_dedicated_readonly_transaction_enforces_postgres_read_only_and_timeout(session, temp_dir):
    ws = _workspace(session, "ReadOnly Test")
    _upload(session, ws.id, "items.csv", "item_code,qty\nA-1,10\n", temp_dir)

    # 1. PostgreSQL server-level SET TRANSACTION READ ONLY rejects INSERT & DELETE (SQLSTATE 25006).
    with pytest.raises(DBAPIError) as write_exc:
        with readonly_transaction(session, timeout_ms=2000) as conn:
            conn.execute(insert(Workspace).values(id=uuid4(), name="Should Fail", slug="should-fail"))
    orig = write_exc.value.orig
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    assert sqlstate == "25006"

    # 2. Application-level execute_readonly_select rejects non-Select SQLAlchemy objects.
    with readonly_transaction(session, timeout_ms=2000) as conn:
        with pytest.raises(QueryExecutionError) as guard_exc:
            execute_readonly_select(conn, delete(StructuredRecord))  # type: ignore[arg-type]
        assert guard_exc.value.code == "write_operation_forbidden"

    # 3. Statement timeout cancels slow queries cleanly (SQLSTATE 57014).
    with pytest.raises(DBAPIError) as timeout_exc:
        with readonly_transaction(session, timeout_ms=100) as conn:
            conn.execute(text("SELECT pg_sleep(0.5)"))
    t_orig = timeout_exc.value.orig
    t_sqlstate = getattr(t_orig, "sqlstate", None) or getattr(t_orig, "pgcode", None)
    assert t_sqlstate == "57014"
