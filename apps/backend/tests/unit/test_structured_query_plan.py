"""Pure unit tests for catalog discovery, Pydantic query plans, and validation rules."""

from datetime import date
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from relay.structured.query.catalog import (
    CatalogColumn,
    CatalogTable,
    DatasetStatusEntry,
    WorkspaceCatalog,
    dataset_status_reason,
    discover_safe_relationships,
)
from relay.structured.query.plan import (
    AggregationSpec,
    ColumnSelection,
    DateRangeFilter,
    FilterCondition,
    FilterGroup,
    FilterSubGroup,
    JoinSpec,
    PlannerDecision,
    SortSpec,
    StructuredQueryPlan,
    TableRef,
)
from relay.structured.query.validate import PlanValidationError, validate_plan


def _column(
    table_id: UUID,
    ordinal: int,
    source_name: str,
    *,
    inferred_type: str = "string",
    semantic_role: str | None = None,
    null_count: int = 0,
    distinct_count: int = 3,
    duplicate_count: int = 0,
    has_ambiguous_dates: bool = False,
    has_inconsistent_currency: bool = False,
    has_formulas: bool = False,
) -> CatalogColumn:
    return CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=ordinal,
        source_name=source_name,
        inferred_type=inferred_type,
        semantic_role=semantic_role,
        semantic_label=semantic_role,
        semantic_confidence=0.92 if semantic_role else None,
        semantic_origin="system" if semantic_role else "unresolved",
        validation_status="inferred" if semantic_role else "unresolved",
        null_count=null_count,
        distinct_count=distinct_count,
        duplicate_count=duplicate_count,
        sample_values=("sample",),
        has_ambiguous_dates=has_ambiguous_dates,
        has_inconsistent_currency=has_inconsistent_currency,
        has_formulas=has_formulas,
    )


def _sample_catalog() -> tuple[WorkspaceCatalog, dict[str, CatalogTable], dict[str, CatalogColumn]]:
    invoices_ds = uuid4()
    invoices_v = uuid4()
    invoices_tid = uuid4()
    inv_no = _column(invoices_tid, 0, "invoice_number", semantic_role="invoice_number", distinct_count=4, duplicate_count=0)
    inv_vid = _column(invoices_tid, 1, "vendor_id", semantic_role="vendor_id", distinct_count=2, duplicate_count=2)
    inv_date = _column(invoices_tid, 2, "invoice_date", inferred_type="date", semantic_role="invoice_date")
    inv_amount = _column(invoices_tid, 3, "amount", inferred_type="decimal", semantic_role="amount")
    inv_currency = _column(invoices_tid, 4, "currency", inferred_type="string", semantic_role="currency")
    invoices = CatalogTable(
        id=invoices_tid,
        dataset_id=invoices_ds,
        dataset_name="Invoices",
        version_id=invoices_v,
        version_number=1,
        filename="invoices.csv",
        name="Invoices",
        position=0,
        row_count=4,
        column_count=5,
        blank_row_count=0,
        suggested_domain="invoices",
        domain_confidence=0.9,
        columns=(inv_no, inv_vid, inv_date, inv_amount, inv_currency),
    )

    vendors_ds = uuid4()
    vendors_v = uuid4()
    vendors_tid = uuid4()
    ven_vid = _column(vendors_tid, 0, "vendor_id", semantic_role="vendor_id", distinct_count=2, duplicate_count=0)
    ven_name = _column(vendors_tid, 1, "vendor_name", semantic_role="vendor_name", distinct_count=2, duplicate_count=0)
    vendors = CatalogTable(
        id=vendors_tid,
        dataset_id=vendors_ds,
        dataset_name="Vendors",
        version_id=vendors_v,
        version_number=1,
        filename="vendors.csv",
        name="Vendors",
        position=0,
        row_count=2,
        column_count=2,
        blank_row_count=0,
        suggested_domain="vendors",
        domain_confidence=1.0,
        columns=(ven_vid, ven_name),
    )

    # Dirty vendors table with duplicate vendor_id (unsafe join target)
    dup_vendors_ds = uuid4()
    dup_vendors_tid = uuid4()
    dup_vid = _column(dup_vendors_tid, 0, "vendor_id", semantic_role="vendor_id", distinct_count=2, duplicate_count=1)
    dup_name = _column(dup_vendors_tid, 1, "vendor_name", semantic_role="vendor_name", distinct_count=3, duplicate_count=0)
    dup_vendors = CatalogTable(
        id=dup_vendors_tid,
        dataset_id=dup_vendors_ds,
        dataset_name="Dup Vendors",
        version_id=uuid4(),
        version_number=1,
        filename="dup_vendors.csv",
        name="Dup Vendors",
        position=0,
        row_count=3,
        column_count=2,
        blank_row_count=0,
        suggested_domain="vendors",
        domain_confidence=1.0,
        columns=(dup_vid, dup_name),
    )

    failed_ds = uuid4()
    failed_entry = DatasetStatusEntry(
        dataset_id=failed_ds,
        dataset_name="Broken Budgets",
        availability="failed",
        version_id=uuid4(),
        version_number=2,
        previous_version_id=uuid4(),
        filename="budgets_v2.csv",
        status="failed",
        error_detail="Validation found 2 blocking errors.",
        error_count=2,
        warning_count=0,
        reason=dataset_status_reason(
            dataset_name="Broken Budgets",
            availability="failed",
            version_number=2,
            previous_version_id=uuid4(),
            status="failed",
            error_detail="Validation found 2 blocking errors.",
            error_count=2,
        ),
    )

    tables = (invoices, vendors, dup_vendors)
    rels = discover_safe_relationships(tables)
    statuses = (
        DatasetStatusEntry(
            dataset_id=invoices_ds,
            dataset_name="Invoices",
            availability="queryable",
            version_id=invoices_v,
            version_number=1,
            previous_version_id=None,
            filename="invoices.csv",
            status="ready",
            error_detail=None,
            error_count=0,
            warning_count=0,
            reason="Dataset 'Invoices' (version 1) is ready and queryable.",
        ),
        DatasetStatusEntry(
            dataset_id=vendors_ds,
            dataset_name="Vendors",
            availability="queryable",
            version_id=vendors_v,
            version_number=1,
            previous_version_id=None,
            filename="vendors.csv",
            status="ready",
            error_detail=None,
            error_count=0,
            warning_count=0,
            reason="Dataset 'Vendors' (version 1) is ready and queryable.",
        ),
        failed_entry,
    )
    catalog = WorkspaceCatalog(tables=tables, relationships=rels, dataset_statuses=statuses)
    return (
        catalog,
        {"invoices": invoices, "vendors": vendors, "dup_vendors": dup_vendors, "failed_ds": failed_ds},
        {
            "inv_no": inv_no,
            "inv_vid": inv_vid,
            "inv_date": inv_date,
            "inv_amount": inv_amount,
            "inv_currency": inv_currency,
            "ven_vid": ven_vid,
            "ven_name": ven_name,
            "dup_vid": dup_vid,
            "dup_name": dup_name,
        },
    )


def test_relationship_discovery_allows_many_to_one_unique_dimension_and_blocks_fanout():
    catalog, tables, cols = _sample_catalog()
    invoices = tables["invoices"]
    vendors = tables["vendors"]
    dup_vendors = tables["dup_vendors"]

    safe = catalog.find_relationship(invoices.id, cols["inv_vid"].id, vendors.id, cols["ven_vid"].id)
    assert safe is not None
    assert safe.cardinality == "many_to_one"
    assert safe.right_is_unique is True
    assert safe.safe_for_aggregation is True

    # Reverse direction (vendors -> invoices) is one-to-many and must NOT be emitted.
    reverse = catalog.find_relationship(vendors.id, cols["ven_vid"].id, invoices.id, cols["inv_vid"].id)
    assert reverse is None

    # Joining to a dimension with duplicate keys must NOT be emitted.
    fanout = catalog.find_relationship(invoices.id, cols["inv_vid"].id, dup_vendors.id, cols["dup_vid"].id)
    assert fanout is None


def test_valid_plan_with_safe_join_aggregation_and_filter_passes():
    catalog, tables, cols = _sample_catalog()
    invoices = tables["invoices"]
    vendors = tables["vendors"]

    plan = StructuredQueryPlan(
        interpreted_intent="Total QAR invoice amount by vendor in Q4 2025",
        source=TableRef(dataset_id=invoices.dataset_id, table_id=invoices.id),
        joins=[
            JoinSpec(
                left_table_id=invoices.id,
                left_column_id=cols["inv_vid"].id,
                right_dataset_id=vendors.dataset_id,
                right_table_id=vendors.id,
                right_column_id=cols["ven_vid"].id,
                join_type="left",
            )
        ],
        select=[ColumnSelection(table_id=vendors.id, column_id=cols["ven_name"].id, alias="vendor")],
        aggregations=[
            AggregationSpec(
                function="sum",
                table_id=invoices.id,
                column_id=cols["inv_amount"].id,
                alias="total_amount",
            )
        ],
        filters=FilterGroup(
            logic="and",
            conditions=[
                FilterCondition(
                    table_id=invoices.id,
                    column_id=cols["inv_currency"].id,
                    operator="eq",
                    value="QAR",
                )
            ],
        ),
        date_ranges=[
            DateRangeFilter(
                table_id=invoices.id,
                column_id=cols["inv_date"].id,
                start=date(2025, 10, 1),
                end=date(2025, 12, 31),
            )
        ],
        group_by=[ColumnSelection(table_id=vendors.id, column_id=cols["ven_name"].id, alias="vendor")],
        sort=[SortSpec(target="total_amount", direction="desc")],
        limit=10,
    )

    validated = validate_plan(plan, catalog)
    assert validated.source_table.id == invoices.id
    assert len(validated.joins) == 1
    assert validated.joins[0].relationship.cardinality == "many_to_one"
    assert len(validated.monetary_checks) == 1
    assert validated.monetary_checks[0].currency_filtered_to == "QAR"
    assert validated.monetary_checks[0].currency_grouped is False
    assert len(validated.applied_filters) == 2


def test_unsafe_fanout_join_is_rejected():
    catalog, tables, cols = _sample_catalog()
    invoices = tables["invoices"]
    dup_vendors = tables["dup_vendors"]

    plan = StructuredQueryPlan(
        interpreted_intent="Sum invoices by duplicate vendor table",
        source=TableRef(dataset_id=invoices.dataset_id, table_id=invoices.id),
        joins=[
            JoinSpec(
                left_table_id=invoices.id,
                left_column_id=cols["inv_vid"].id,
                right_dataset_id=dup_vendors.dataset_id,
                right_table_id=dup_vendors.id,
                right_column_id=cols["dup_vid"].id,
            )
        ],
        aggregations=[
            AggregationSpec(
                function="sum",
                table_id=invoices.id,
                column_id=cols["inv_amount"].id,
                alias="total_amount",
            )
        ],
    )

    with pytest.raises(PlanValidationError) as exc:
        validate_plan(plan, catalog)
    assert exc.value.code == "unsafe_join_fanout"
    assert exc.value.clarification is True


def test_failed_dataset_status_explains_no_silent_fallback():
    catalog, tables, _cols = _sample_catalog()
    failed_ds = tables["failed_ds"]

    plan = StructuredQueryPlan(
        interpreted_intent="Query failed dataset",
        source=TableRef(dataset_id=failed_ds, table_id=uuid4()),
        aggregations=[AggregationSpec(function="count", table_id=uuid4(), alias="row_count")],
    )

    with pytest.raises(PlanValidationError) as exc:
        validate_plan(plan, catalog)
    assert exc.value.code == "dataset_failed"
    assert "does not silently fall back" in exc.value.message
    assert "version 2" in exc.value.message


def test_ambiguous_currency_symbol_filter_requires_clarification():
    catalog, tables, cols = _sample_catalog()
    invoices = tables["invoices"]

    plan = StructuredQueryPlan(
        interpreted_intent="Filter by dollar sign",
        source=TableRef(dataset_id=invoices.dataset_id, table_id=invoices.id),
        select=[ColumnSelection(table_id=invoices.id, column_id=cols["inv_no"].id)],
        filters=FilterGroup(
            logic="and",
            conditions=[
                FilterCondition(
                    table_id=invoices.id,
                    column_id=cols["inv_currency"].id,
                    operator="eq",
                    value="$",
                )
            ],
        ),
    )

    with pytest.raises(PlanValidationError) as exc:
        validate_plan(plan, catalog)
    assert exc.value.code == "ambiguous_currency_filter"
    assert exc.value.clarification is True


def test_ambiguous_date_column_without_date_order_requires_clarification():
    ds_id = uuid4()
    tid = uuid4()
    ambig_date = _column(tid, 0, "invoice_date", inferred_type="date", semantic_role="invoice_date", has_ambiguous_dates=True)
    amt = _column(tid, 1, "amount", inferred_type="decimal", semantic_role="amount")
    table = CatalogTable(
        id=tid,
        dataset_id=ds_id,
        dataset_name="Ambiguous Invoices",
        version_id=uuid4(),
        version_number=1,
        filename="ambig.csv",
        name="Invoices",
        position=0,
        row_count=2,
        column_count=2,
        blank_row_count=0,
        suggested_domain="invoices",
        domain_confidence=0.9,
        columns=(ambig_date, amt),
    )
    catalog = WorkspaceCatalog(tables=(table,))

    plan = StructuredQueryPlan(
        interpreted_intent="Invoices in January 2026",
        source=TableRef(dataset_id=ds_id, table_id=tid),
        select=[ColumnSelection(table_id=tid, column_id=ambig_date.id)],
        date_ranges=[DateRangeFilter(table_id=tid, column_id=ambig_date.id, start=date(2026, 1, 1), end=date(2026, 1, 31))],
    )

    with pytest.raises(PlanValidationError) as exc:
        validate_plan(plan, catalog)
    assert exc.value.code == "ambiguous_date_format"
    assert exc.value.clarification is True

    # Supplying explicit date_order resolves the static ambiguity gate.
    clarified = plan.model_copy(update={"date_order": "dmy"})
    validated = validate_plan(clarified, catalog)
    assert validated.plan.date_order == "dmy"


def test_plan_schema_rejects_bad_operands_limits_and_extra_fields():
    tid = uuid4()
    cid = uuid4()
    with pytest.raises(ValidationError):
        FilterCondition(table_id=tid, column_id=cid, operator="is_null", value="x")
    with pytest.raises(ValidationError):
        FilterCondition(table_id=tid, column_id=cid, operator="in", values=[])
    with pytest.raises(ValidationError):
        AggregationSpec(function="sum", table_id=tid, column_id=None, alias="total")
    with pytest.raises(ValidationError):
        AggregationSpec(function="sum", table_id=tid, column_id=cid, distinct=True, alias="total")
    with pytest.raises(ValidationError):
        DateRangeFilter(table_id=tid, column_id=cid, start=date(2026, 5, 1), end=date(2026, 1, 1))
    with pytest.raises(ValidationError):
        StructuredQueryPlan(
            interpreted_intent="Too high limit",
            source=TableRef(dataset_id=uuid4(), table_id=tid),
            select=[ColumnSelection(table_id=tid, column_id=cid)],
            limit=500,
        )
    with pytest.raises(ValidationError):
        PlannerDecision(status="plan", plan=None)


def test_validation_rejects_unaggregated_select_and_type_mismatches():
    catalog, tables, cols = _sample_catalog()
    invoices = tables["invoices"]

    # Non-grouped column with aggregation
    bad_group = StructuredQueryPlan(
        interpreted_intent="Bad group",
        source=TableRef(dataset_id=invoices.dataset_id, table_id=invoices.id),
        select=[ColumnSelection(table_id=invoices.id, column_id=cols["inv_no"].id)],
        aggregations=[AggregationSpec(function="sum", table_id=invoices.id, column_id=cols["inv_amount"].id, alias="total")],
    )
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(bad_group, catalog)
    assert exc.value.code == "unaggregated_select_column"

    # SUM on text column
    bad_sum = StructuredQueryPlan(
        interpreted_intent="Sum invoice number",
        source=TableRef(dataset_id=invoices.dataset_id, table_id=invoices.id),
        aggregations=[AggregationSpec(function="sum", table_id=invoices.id, column_id=cols["inv_no"].id, alias="total")],
    )
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(bad_sum, catalog)
    assert exc.value.code == "incompatible_aggregation"

    # Nested AND/OR filter validation with bad numeric value
    bad_num = StructuredQueryPlan(
        interpreted_intent="Filter amount by text",
        source=TableRef(dataset_id=invoices.dataset_id, table_id=invoices.id),
        select=[ColumnSelection(table_id=invoices.id, column_id=cols["inv_no"].id)],
        filters=FilterGroup(
            logic="or",
            groups=[
                FilterSubGroup(
                    logic="and",
                    conditions=[
                        FilterCondition(
                            table_id=invoices.id,
                            column_id=cols["inv_amount"].id,
                            operator="gt",
                            value="not-a-number",
                        )
                    ],
                )
            ],
        ),
    )
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(bad_num, catalog)
    assert exc.value.code == "invalid_numeric_filter"


def test_scalar_filter_accepts_redundant_values_list_from_the_planner():
    table_id = uuid4()
    column_id = uuid4()
    empty = FilterCondition.model_validate(
        {
            "table_id": table_id,
            "column_id": column_id,
            "operator": "eq",
            "value": 2025,
            "values": [],
        }
    )
    assert empty.value == 2025
    assert empty.values is None
    duplicate = FilterCondition.model_validate(
        {
            "table_id": table_id,
            "column_id": column_id,
            "operator": "eq",
            "value": "Finance",
            "values": ["Finance"],
        }
    )
    assert duplicate.value == "Finance"
    assert duplicate.values is None
    with pytest.raises(ValidationError):
        FilterCondition.model_validate(
            {
                "table_id": table_id,
                "column_id": column_id,
                "operator": "eq",
                "value": 2025,
                "values": [2024],
            }
        )


def test_catalog_render_for_llm_is_compact_metadata_only():
    catalog, _tables, _cols = _sample_catalog()
    rendered = catalog.render_for_llm()
    assert len(rendered["queryable_datasets"]) == 3
    assert len(rendered["unavailable_datasets"]) == 1
    assert rendered["unavailable_datasets"][0]["availability"] == "failed"
    assert len(rendered["verified_relationships"]) == 1
    assert rendered["verified_relationships"][0]["cardinality"] == "many_to_one"
    assert "records" not in rendered["queryable_datasets"][0]["tables"][0]
