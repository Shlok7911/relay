"""R3.13 relationship evidence, paths, and fan-out guards. No database and no model."""

from decimal import Decimal
from uuid import uuid4

import pytest

from relay.structured.query.catalog import CatalogColumn, CatalogRelationship, CatalogTable, WorkspaceCatalog
from relay.structured.query.plan import AggregationSpec, JoinSpec, StructuredQueryPlan, TableRef
from relay.structured.query.validate import PlanValidationError, validate_plan
from relay.structured.relationships.evidence import (
    ColumnSignal,
    ProfileStats,
    build_evidence,
    family_for,
    types_compatible,
)
from relay.structured.relationships.graph import GraphEdge, find_paths


def test_similar_names_without_a_key_family_are_not_candidates():
    assert family_for(source_name="vendor_name", semantic_role="vendor_name") is None
    assert family_for(source_name="amount", semantic_role="amount") is None
    assert family_for(source_name="employee_ref", semantic_role=None) == "employee"
    assert family_for(source_name="po_number", semantic_role="purchase_order_id") == "purchase_order"


def test_decimal_amounts_are_not_compatible_keys():
    assert types_compatible("decimal", "decimal") is False
    assert types_compatible("string", "integer") is True
    assert types_compatible("date", "string") is False


def test_high_confidence_is_not_approval():
    evidence = build_evidence(
        family="vendor",
        source=ColumnSignal("vendor_id", "string", "vendor_id", "invoices"),
        target=ColumnSignal("vendor_id", "string", "vendor_id", "vendors"),
        stats=ProfileStats(4, 2, 4, 2, 2, 2, 2),
        semantic_roles_match=True,
    )
    assert evidence.validation_status == "high_confidence_candidate"
    assert evidence.cardinality == "many_to_one"
    assert evidence.confidence >= Decimal("0.75")
    assert evidence.referential_coverage == Decimal("1.0000")
    assert "does not approve" in evidence.explanation


def test_many_to_many_is_rejected_with_fan_out_warning():
    evidence = build_evidence(
        family="vendor",
        source=ColumnSignal("vendor_id", "string", "vendor_id", "invoices"),
        target=ColumnSignal("vendor_id", "string", "vendor_id", "payments"),
        stats=ProfileStats(6, 6, 6, 6, 2, 2, 2),
        semantic_roles_match=True,
    )
    assert evidence.cardinality == "many_to_many"
    assert evidence.validation_status == "rejected"
    assert evidence.fan_out_risk == "unsafe"
    assert evidence.executable_shape is False


def test_zero_overlap_is_rejected():
    evidence = build_evidence(
        family="project",
        source=ColumnSignal("project_id", "string", "project_id", "expenses"),
        target=ColumnSignal("project_id", "string", "project_id", "projects"),
        stats=ProfileStats(3, 3, 3, 3, 3, 3, 0),
        semantic_roles_match=True,
    )
    assert evidence.validation_status == "rejected"
    assert evidence.referential_coverage == Decimal("0")


def test_ambiguous_paths_are_not_chosen():
    left, mid, right = uuid4(), uuid4(), uuid4()
    edges = (
        GraphEdge("a", left, right, "many_to_one", "vendor_id", "vendor_id"),
        GraphEdge("b", left, right, "many_to_one", "vendor_name", "legal_name"),
    )
    result = find_paths(edges, {left}, {right}, max_edges=3)
    assert result.status == "ambiguous"
    assert len(result.paths) == 2


def test_missing_and_unsafe_paths():
    left, right = uuid4(), uuid4()
    none = find_paths((), {left}, {right}, max_edges=3)
    assert none.status == "none"
    unsafe = find_paths(
        (GraphEdge("m", left, right, "many_to_many", "tag", "tag"),),
        {left},
        {right},
        max_edges=3,
    )
    assert unsafe.status in {"none", "unsafe"}


def test_parent_amount_sum_is_blocked_and_fact_sum_is_allowed():
    invoices, payments, amount, invoice_key, payment_key = _fanout_catalog()
    parent_sum = StructuredQueryPlan(
        interpreted_intent="Sum invoice amounts through payments",
        source=TableRef(dataset_id=payments.dataset_id, table_id=payments.id),
        joins=[
            JoinSpec(
                left_table_id=payments.id,
                left_column_id=payment_key.id,
                right_dataset_id=invoices.dataset_id,
                right_table_id=invoices.id,
                right_column_id=invoice_key.id,
            )
        ],
        aggregations=[
            AggregationSpec(function="sum", table_id=invoices.id, column_id=amount.id, alias="total")
        ],
    )
    catalog = invoices_catalog(invoices, payments, payment_key, invoice_key)
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(parent_sum, catalog)
    assert exc.value.code == "financial_grain_fanout"

    fact_sum = parent_sum.model_copy(
        update={
            "aggregations": [
                AggregationSpec(
                    function="sum",
                    table_id=payments.id,
                    column_id=next(column.id for column in payments.columns if column.source_name == "paid"),
                    alias="total",
                )
            ]
        }
    )
    validated = validate_plan(fact_sum, catalog)
    assert validated.aggregations[0].table.id == payments.id


def test_employee_count_is_not_multiplied_by_child_rows():
    invoices, payments, _amount, invoice_key, payment_key = _fanout_catalog()
    catalog = invoices_catalog(invoices, payments, payment_key, invoice_key)
    plan = StructuredQueryPlan(
        interpreted_intent="Count invoices after joining payments",
        source=TableRef(dataset_id=payments.dataset_id, table_id=payments.id),
        joins=[
            JoinSpec(
                left_table_id=payments.id,
                left_column_id=payment_key.id,
                right_dataset_id=invoices.dataset_id,
                right_table_id=invoices.id,
                right_column_id=invoice_key.id,
            )
        ],
        aggregations=[AggregationSpec(function="count", table_id=invoices.id, alias="invoice_count")],
    )
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(plan, catalog)
    assert exc.value.code == "entity_count_fanout"


def _column(table_id, name, inferred, role, *, distinct, duplicate):
    return CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=0 if name.endswith("id") or name == "invoice_number" else 1,
        source_name=name,
        inferred_type=inferred,
        semantic_role=role,
        semantic_label=role,
        semantic_confidence=0.9,
        semantic_origin="system",
        validation_status="inferred",
        null_count=0,
        distinct_count=distinct,
        duplicate_count=duplicate,
    )


def _fanout_catalog():
    invoice_id = uuid4()
    payment_id = uuid4()
    invoice_key = _column(invoice_id, "invoice_number", "string", "invoice_number", distinct=2, duplicate=0)
    amount = CatalogColumn(
        id=uuid4(),
        table_id=invoice_id,
        ordinal=1,
        source_name="amount",
        inferred_type="decimal",
        semantic_role="amount",
        semantic_label="amount",
        semantic_confidence=0.9,
        semantic_origin="system",
        validation_status="inferred",
        null_count=0,
        distinct_count=2,
        duplicate_count=0,
    )
    payment_key = _column(payment_id, "invoice_number", "string", "invoice_number", distinct=2, duplicate=3)
    paid = CatalogColumn(
        id=uuid4(),
        table_id=payment_id,
        ordinal=1,
        source_name="paid",
        inferred_type="decimal",
        semantic_role="amount",
        semantic_label="amount",
        semantic_confidence=0.9,
        semantic_origin="system",
        validation_status="inferred",
        null_count=0,
        distinct_count=4,
        duplicate_count=0,
    )
    invoices = CatalogTable(
        id=invoice_id,
        dataset_id=uuid4(),
        dataset_name="Invoices",
        version_id=uuid4(),
        version_number=1,
        filename="invoices.csv",
        name="invoices",
        position=0,
        row_count=2,
        column_count=2,
        blank_row_count=0,
        suggested_domain="invoices",
        domain_confidence=0.9,
        columns=(invoice_key, amount),
    )
    payments = CatalogTable(
        id=payment_id,
        dataset_id=uuid4(),
        dataset_name="Payments",
        version_id=uuid4(),
        version_number=1,
        filename="payments.csv",
        name="payments",
        position=0,
        row_count=5,
        column_count=2,
        blank_row_count=0,
        suggested_domain="payments",
        domain_confidence=0.9,
        columns=(payment_key, paid),
    )
    return invoices, payments, amount, invoice_key, payment_key


def invoices_catalog(invoices, payments, payment_key, invoice_key):
    relationship = CatalogRelationship(
        id="pay-to-inv",
        left_dataset_id=payments.dataset_id,
        left_table_id=payments.id,
        left_table_name=payments.name,
        left_column_id=payment_key.id,
        left_column_name=payment_key.source_name,
        right_dataset_id=invoices.dataset_id,
        right_table_id=invoices.id,
        right_table_name=invoices.name,
        right_column_id=invoice_key.id,
        right_column_name=invoice_key.source_name,
        semantic_role="invoice",
        cardinality="many_to_one",
        right_is_unique=True,
        safe_for_aggregation=True,
    )
    return WorkspaceCatalog(tables=(invoices, payments), relationships=(relationship,))
