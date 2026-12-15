"""R3.14 cross-dataset planning. No database and no model calls."""

from uuid import uuid4

from relay.structured.query.catalog import CatalogColumn, CatalogRelationship, CatalogTable, WorkspaceCatalog
from relay.structured.query.validate import validate_plan
from relay.structured.relationships.business import (
    blocker_text,
    combination_decision,
    interpret_business,
)
from relay.structured.relationships.questions import interpret_cross_dataset


def test_pending_project_path_is_not_executed():
    catalog, *_rest = _catalog(include_relationship=False)
    outcome = interpret_business(None, uuid4(), "What is the total purchase order value by project?", catalog, started=0, timeout_ms=1000)
    assert outcome is not None
    assert outcome.plan is None
    assert outcome.response is not None
    assert outcome.response.status == "clarification_needed"
    assert "not approved" in outcome.response.answer.lower() or "no approved" in outcome.response.answer.lower()


def test_cross_dataset_entry_keeps_po_and_invoice_project_questions():
    """Same-table expense project grouping must not skip PO/invoice governance."""

    catalog, *_rest = _catalog(include_relationship=False)
    workspace_id = uuid4()
    po = interpret_cross_dataset(
        None,  # type: ignore[arg-type]
        workspace_id,
        "What is the total purchase order value by project?",
        catalog,
        memory=None,
        started=0,
        timeout_ms=1000,
    )
    assert po is not None
    assert po.response is not None
    assert po.response.status == "clarification_needed"
    assert "not approved" in po.response.answer.lower() or "no approved" in po.response.answer.lower()
    invoice = interpret_cross_dataset(
        None,  # type: ignore[arg-type]
        workspace_id,
        "What are invoice totals by project?",
        catalog,
        memory=None,
        started=0,
        timeout_ms=1000,
    )
    # Fixture catalog has no invoices table; the point is the business path still runs.
    assert invoice is not None
    assert invoice.response is not None
    assert invoice.response.status in {"clarification_needed", "unsupported"}
    expense = interpret_cross_dataset(
        None,  # type: ignore[arg-type]
        workspace_id,
        "Show 2024 transaction expenditure grouped by project.",
        catalog,
        memory=None,
        started=0,
        timeout_ms=1000,
    )
    assert expense is None


def test_approved_vendor_path_sums_the_purchase_order_grain():
    catalog, orders, _vendors, relationship = _catalog(include_relationship=True)
    outcome = interpret_business(
        None,
        uuid4(),
        "What is the total purchase order value by vendor?",
        catalog,
        started=0,
        timeout_ms=1000,
    )
    assert outcome is not None and outcome.plan is not None
    assert outcome.scope == "cross_dataset"
    assert outcome.plan.aggregations[0].table_id == orders.id
    assert outcome.plan.joins[0].right_table_id == relationship.right_table_id
    validated = validate_plan(outcome.plan, catalog)
    assert validated.aggregations[0].table.id == orders.id
    assert validated.joins[0].relationship.id == relationship.id


def test_without_approval_vendor_totals_stay_on_the_purchase_order():
    catalog, orders, _vendors, _relationship = _catalog(include_relationship=False)
    outcome = interpret_business(
        None,
        uuid4(),
        "What is the total purchase order value by vendor?",
        catalog,
        started=0,
        timeout_ms=1000,
    )
    assert outcome is not None and outcome.plan is not None
    assert outcome.plan.joins == []
    assert outcome.scope == "single_dataset"
    assert outcome.plan.aggregations[0].table_id == orders.id
    assert "was not joined" in outcome.plan.interpreted_intent.lower() or "no approved" in outcome.plan.interpreted_intent.lower()


def test_ambiguous_paths_are_not_chosen():
    catalog, _orders, vendors, first = _catalog(include_relationship=True)
    second = CatalogRelationship(
        id=str(uuid4()),
        left_dataset_id=first.left_dataset_id,
        left_table_id=first.left_table_id,
        left_table_name=first.left_table_name,
        left_column_id=next(column.id for column in catalog.table_by_id(first.left_table_id).columns if column.source_name == "vendor_name"),
        left_column_name="vendor_name",
        right_dataset_id=first.right_dataset_id,
        right_table_id=first.right_table_id,
        right_table_name=first.right_table_name,
        right_column_id=next(column.id for column in vendors.columns if column.source_name == "legal_name"),
        right_column_name="legal_name",
        semantic_role="vendor",
        cardinality="many_to_one",
        right_is_unique=True,
        safe_for_aggregation=True,
    )
    catalog = WorkspaceCatalog(tables=catalog.tables, relationships=catalog.relationships + (second,))
    outcome = interpret_business(None, uuid4(), "Total purchase order value by vendor", catalog, started=0, timeout_ms=1000)
    assert outcome is not None and outcome.plan is None
    assert outcome.response is not None
    assert outcome.response.status == "clarification_needed"
    assert "path" in outcome.response.answer.lower()


def test_reversed_relationship_is_not_used():
    catalog, orders, vendors, forward = _catalog(include_relationship=True)
    reversed_edge = CatalogRelationship(
        id=str(uuid4()),
        left_dataset_id=vendors.dataset_id,
        left_table_id=vendors.id,
        left_table_name=vendors.name,
        left_column_id=next(column.id for column in vendors.columns if column.source_name == "vendor_id"),
        left_column_name="vendor_id",
        right_dataset_id=orders.dataset_id,
        right_table_id=orders.id,
        right_table_name=orders.name,
        right_column_id=next(column.id for column in orders.columns if column.source_name == "vendor_id"),
        right_column_name="vendor_id",
        semantic_role="vendor",
        cardinality="many_to_one",
        right_is_unique=False,
        safe_for_aggregation=True,
    )
    catalog = WorkspaceCatalog(tables=catalog.tables, relationships=(reversed_edge,))
    outcome = interpret_business(None, uuid4(), "Total purchase order value by vendor", catalog, started=0, timeout_ms=1000)
    assert outcome is not None
    assert outcome.plan is None or outcome.plan.joins == []
    if outcome.plan is None:
        assert outcome.response is not None
        assert "multiply" in outcome.response.answer.lower()
    else:
        assert forward.id not in {item.right_table_id for item in outcome.plan.joins}


def test_two_fact_tables_are_not_summed_together():
    assert combination_decision("Add purchase order totals and invoice totals into one expenditure by vendor") == "refuse"
    assert combination_decision("Show vendor invoice totals alongside purchase order totals") == "alongside"
    catalog = _catalog(include_relationship=True)[0]
    refused = interpret_business(
        None,
        uuid4(),
        "Join purchase orders to invoices on vendor_id and sum both amounts",
        catalog,
        started=0,
        timeout_ms=1000,
    )
    assert refused is not None and refused.response is not None
    assert refused.response.status in {"unsupported", "clarification_needed"}
    assert refused.plan is None
    assert "not" in refused.response.answer.lower()


def test_parent_contract_value_is_not_repeated_per_purchase_order():
    catalog = _catalog(include_relationship=True)[0]
    outcome = interpret_business(
        None,
        uuid4(),
        "Sum vendor annual_contract_value for every purchase order",
        catalog,
        started=0,
        timeout_ms=1000,
    )
    assert outcome is not None and outcome.plan is None
    assert outcome.response is not None
    assert "vendor-level" in outcome.response.answer.lower()


def test_unapproved_join_key_is_not_replaced():
    catalog = _catalog(include_relationship=True)[0]
    outcome = interpret_business(
        None,
        uuid4(),
        "Join purchase orders to invoices on vendor_name",
        catalog,
        started=0,
        timeout_ms=1000,
    )
    assert outcome is not None and outcome.plan is None
    assert outcome.response is not None
    assert "vendor_name" in outcome.response.answer
    assert "will not substitute" in outcome.response.answer.lower()


def test_settlement_conversion_is_refused():
    catalog = _catalog(include_relationship=True)[0]
    outcome = interpret_business(
        None,
        uuid4(),
        "Convert purchase order totals by vendor using a settlement rate",
        catalog,
        started=0,
        timeout_ms=1000,
    )
    assert outcome is not None and outcome.response is not None
    assert outcome.response.status == "unsupported"
    assert "settlement" in outcome.response.answer.lower()


def test_blocker_messages_distinguish_pending_and_stale():
    pending = type("Row", (), {"validation_status": "high_confidence_candidate", "approval_status": "pending", "cardinality": "many_to_one", "fan_out_risk": "controlled"})()
    stale = type("Row", (), {"validation_status": "stale", "approval_status": "approved", "cardinality": "many_to_one", "fan_out_risk": "controlled"})()
    assert "approval is required" in blocker_text([pending]).lower()
    assert "stale" in blocker_text([stale]).lower()
    assert "revalidate" in blocker_text([stale]).lower()


def _column(table_id, name, inferred, role, *, ordinal, distinct, duplicate):
    return CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=ordinal,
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


def _table(name, dataset_name, columns):
    table_id = columns[0].table_id
    return CatalogTable(
        id=table_id,
        dataset_id=uuid4(),
        dataset_name=dataset_name,
        version_id=uuid4(),
        version_number=1,
        filename=f"{name}.csv",
        name=name,
        position=0,
        row_count=4,
        column_count=len(columns),
        blank_row_count=0,
        suggested_domain=None,
        domain_confidence=None,
        columns=tuple(columns),
    )


def _catalog(include_relationship: bool):
    order_id = uuid4()
    vendor_id = uuid4()
    orders = _table(
        "purchase_orders",
        "Purchase Orders",
        [
            _column(order_id, "po_number", "string", "purchase_order_id", ordinal=0, distinct=4, duplicate=0),
            _column(order_id, "vendor_id", "string", "vendor_id", ordinal=1, distinct=2, duplicate=2),
            _column(order_id, "vendor_name", "string", "vendor_name", ordinal=2, distinct=2, duplicate=2),
            _column(order_id, "total_amount", "decimal", "amount", ordinal=3, distinct=4, duplicate=0),
            _column(order_id, "currency", "string", "currency", ordinal=4, distinct=1, duplicate=3),
            _column(order_id, "project_id", "string", "project_id", ordinal=5, distinct=2, duplicate=1),
        ],
    )
    vendors = _table(
        "vendor_master",
        "Vendor Master",
        [
            _column(vendor_id, "vendor_id", "string", "vendor_id", ordinal=0, distinct=2, duplicate=0),
            _column(vendor_id, "legal_name", "string", "vendor_name", ordinal=1, distinct=2, duplicate=0),
        ],
    )
    project_table_id = uuid4()
    projects = _table(
        "project_register",
        "Project Register",
        [
            _column(project_table_id, "project_id", "string", "project_id", ordinal=0, distinct=2, duplicate=0),
            _column(project_table_id, "project_name", "string", "project_name", ordinal=1, distinct=2, duplicate=0),
        ],
    )
    relationship = CatalogRelationship(
        id=str(uuid4()),
        left_dataset_id=orders.dataset_id,
        left_table_id=orders.id,
        left_table_name=orders.name,
        left_column_id=next(column.id for column in orders.columns if column.source_name == "vendor_id"),
        left_column_name="vendor_id",
        right_dataset_id=vendors.dataset_id,
        right_table_id=vendors.id,
        right_table_name=vendors.name,
        right_column_id=next(column.id for column in vendors.columns if column.source_name == "vendor_id"),
        right_column_name="vendor_id",
        semantic_role="vendor",
        cardinality="many_to_one",
        right_is_unique=True,
        safe_for_aggregation=True,
    )
    catalog = WorkspaceCatalog(
        tables=(orders, vendors, projects),
        relationships=(relationship,) if include_relationship else (),
    )
    return catalog, orders, vendors, relationship
