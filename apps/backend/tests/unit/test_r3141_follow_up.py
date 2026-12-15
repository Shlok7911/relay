"""R3.14.1 follow-up continuity. No database and no model calls.

Client memory is only a hint. These tests check that a short follow-up keeps
the previous metric unless it explicitly asks for something else, and that a
relationship which is not in the approved catalog cannot be executed.
"""

from datetime import date
from uuid import uuid4

from relay.structured.query.catalog import CatalogColumn, CatalogRelationship, CatalogTable, WorkspaceCatalog
from relay.structured.query.continuity import MemoryFilter, StructuredMemory
from relay.structured.query.intelligence import understand_question
from relay.structured.query.validate import validate_plan
from relay.structured.relationships.business import interpret_business, route_label
from relay.structured.relationships.questions import interpret_cross_dataset

TODAY = date(2026, 12, 14)


def test_headcount_follow_up_is_not_recaptured_from_the_original_sentence():
    catalog, directory, _projects, _master = _people_catalog()
    question = "How many employees do we have?\nFollow-up: Break that down by department."
    assert route_label(question) == "Employee headcount by department"
    stolen = interpret_business(None, uuid4(), question, catalog, started=0, timeout_ms=1000)
    assert stolen is None

    memory = StructuredMemory(
        metric_id="employee_count",
        aggregation="count",
        dataset_name=directory.dataset_name,
        source_table_id=str(directory.id),
    )
    continued = understand_question(
        question,
        catalog,
        today=TODAY,
        memory=memory,
        headcount_dataset_id=directory.dataset_id,
    )
    assert continued.action == "answer"
    assert continued.metric_id == "employee_count"
    assert continued.aggregation == "count"
    assert continued.primary is not None
    assert continued.primary.table.id == directory.id
    assert continued.group_by == ("department",)


def test_project_count_follow_up_is_not_recaptured_as_a_new_breakdown():
    catalog, _directory, projects, _master = _people_catalog()
    question = "How many projects are there by department?\nFollow-up: Show the top three."
    assert route_label(question) == "Project counts by department"
    stolen = interpret_business(None, uuid4(), question, catalog, started=0, timeout_ms=1000)
    assert stolen is None
    memory = StructuredMemory(
        metric_id="project_count",
        aggregation="count",
        dataset_name=projects.dataset_name,
        source_table_id=str(projects.id),
        group_by=["department"],
    )
    continued = understand_question(question, catalog, today=TODAY, memory=memory)
    assert continued.action == "answer"
    assert continued.metric_id == "project_count"
    assert continued.aggregation == "count"
    assert continued.group_by == ("department",)
    assert continued.result_limit == 3
    assert continued.primary is not None
    assert continued.primary.table.id == projects.id


def test_top_three_keeps_invoice_metric_path_grouping_filter_and_period():
    catalog, invoices, _orders, relationship = _money_catalog()
    memory = _invoice_memory(invoices, relationship.id)
    outcome = _continue(catalog, "What are invoice totals by vendor?\nFollow-up: Show the top three.", memory)
    assert outcome.plan is not None and outcome.response is None
    plan = outcome.plan
    assert plan.source.table_id == invoices.id
    assert plan.aggregations[0].function == "sum"
    assert plan.aggregations[0].column_id == _id(invoices, "total_amount")
    assert plan.aggregations[0].table_id == invoices.id
    assert plan.limit == 3
    assert [item.alias for item in plan.group_by] == ["vendor", "currency_code"]
    assert plan.joins[0].left_column_id == _id(invoices, "vendor_id")
    assert plan.joins[0].right_table_id == relationship.right_table_id
    assert plan.joins[0].join_type == "left"
    assert plan.date_ranges[0].start == date(2024, 1, 1)
    assert plan.date_ranges[0].end == date(2024, 12, 31)
    assert plan.filters is not None
    assert plan.filters.conditions[0].value == "Paid"
    assert relationship.id in plan.interpreted_intent
    validated = validate_plan(plan, catalog)
    assert validated.aggregations[0].table.id == invoices.id
    assert outcome.memory is not None
    assert outcome.memory.metric_id == "invoice_total"
    assert outcome.memory.group_by == ["vendor"]
    assert outcome.memory.period_label == "2024"
    assert outcome.memory.relationship_ids == [relationship.id]
    assert outcome.memory.reporting_currency is None
    assert outcome.memory.valuation_purpose == "informational"
    assert outcome.memory.filters[0].value == "Paid"


def test_department_follow_up_changes_only_the_grouping():
    catalog, invoices, _orders, relationship = _money_catalog()
    memory = _invoice_memory(invoices, relationship.id)
    outcome = _continue(catalog, "Invoice totals by vendor\nFollow-up: Break that down by department.", memory)
    assert outcome.plan is not None
    plan = outcome.plan
    assert [item.alias for item in plan.group_by] == ["vendor", "department", "currency_code"]
    assert plan.aggregations[0].column_id == _id(invoices, "total_amount")
    assert plan.aggregations[0].function == "sum"
    assert plan.limit == 40
    assert plan.date_ranges[0].start == date(2024, 1, 1)
    assert plan.filters is not None and plan.filters.conditions[0].value == "Paid"
    assert plan.joins[0].right_column_id == relationship.right_column_id
    assert outcome.memory is not None
    assert outcome.memory.metric_id == "invoice_total"
    assert outcome.memory.group_by == ["vendor", "department"]
    assert outcome.memory.period_label == "2024"
    assert outcome.memory.relationship_ids == [relationship.id]
    assert outcome.memory.reporting_currency is None
    validate_plan(plan, catalog)


def test_only_2025_adds_the_period_and_keeps_the_invoice_metric():
    catalog, invoices, _orders, relationship = _money_catalog()
    memory = _invoice_memory(invoices, relationship.id)
    outcome = _continue(catalog, "Invoice totals by vendor\nFollow-up: Only 2025.", memory)
    assert outcome.plan is not None
    plan = outcome.plan
    assert plan.date_ranges[0].start == date(2025, 1, 1)
    assert plan.date_ranges[0].end == date(2025, 12, 31)
    assert plan.aggregations[0].column_id == _id(invoices, "total_amount")
    assert [item.alias for item in plan.group_by] == ["vendor", "currency_code"]
    assert plan.filters is not None and plan.filters.conditions[0].value == "Paid"
    assert outcome.memory is not None
    assert outcome.memory.metric_id == "invoice_total"
    assert outcome.memory.period_label == "2025"
    assert outcome.memory.group_by == ["vendor"]
    assert outcome.memory.relationship_ids == [relationship.id]
    validate_plan(plan, catalog)


def test_period_is_not_dropped_when_the_dataset_has_no_date_column():
    catalog, invoices, _orders, relationship = _money_catalog(include_date=False)
    memory = _invoice_memory(invoices, relationship.id)
    outcome = _continue(catalog, "Invoice totals by vendor\nFollow-up: Show the top three.", memory)
    assert outcome.plan is None
    assert outcome.response is not None
    assert outcome.response.status == "clarification_needed"
    assert "date" in outcome.response.answer.lower()
    assert "metric was not changed" in outcome.response.answer.lower()


def test_invoice_follow_up_does_not_become_a_purchase_order_query():
    catalog, invoices, orders, relationship = _money_catalog()
    explicit = interpret_business(
        None,
        uuid4(),
        "How many employees do we have?\nFollow-up: What is the total purchase order value by vendor?",
        catalog,
        started=0,
        timeout_ms=1000,
    )
    assert explicit is not None and explicit.plan is not None
    assert explicit.plan.source.table_id == orders.id

    outcome = _continue(
        catalog,
        "Invoice totals by vendor\nFollow-up: What is the total purchase order value by vendor?",
        _invoice_memory(invoices, relationship.id),
    )
    assert outcome.plan is None
    assert outcome.response is not None
    assert outcome.response.status == "clarification_needed"
    assert "purchase" in outcome.response.answer.lower()
    assert "invoice" in outcome.response.answer.lower()


def test_ambiguous_follow_up_asks_instead_of_changing_the_metric():
    catalog, invoices, _orders, relationship = _money_catalog()
    outcome = _continue(catalog, "Invoice totals by vendor\nFollow-up: Compare expenses.", _invoice_memory(invoices, relationship.id))
    assert outcome.plan is None
    assert outcome.response is not None
    assert outcome.response.status == "clarification_needed"
    assert "which expenses" in outcome.response.answer.lower()


def test_missing_relationship_cannot_be_reused_from_memory():
    catalog, invoices, _orders, relationship = _money_catalog()
    stale = _invoice_memory(invoices, str(uuid4()))
    outcome = _continue(catalog, "Invoice totals by vendor\nFollow-up: Show the top three.", stale)
    assert outcome.plan is None
    assert outcome.response is not None
    assert outcome.response.status == "clarification_needed"
    assert "no longer approved" in outcome.response.answer.lower()
    assert relationship.id not in outcome.response.answer


def test_many_to_many_relationship_is_not_reused():
    catalog, invoices, _orders, relationship = _money_catalog(cardinality="many_to_many", safe=False)
    outcome = _continue(catalog, "Invoice totals by vendor\nFollow-up: Show the top three.", _invoice_memory(invoices, relationship.id))
    assert outcome.plan is None
    assert outcome.response is not None
    assert "multiply" in outcome.response.answer.lower()


def test_reversed_relationship_is_not_reused():
    catalog, invoices, _orders, relationship = _money_catalog(reversed_edge=True)
    outcome = _continue(catalog, "Invoice totals by vendor\nFollow-up: Show the top three.", _invoice_memory(invoices, relationship.id))
    assert outcome.plan is None
    assert outcome.response is not None
    assert "not reversed" in outcome.response.answer.lower()


def test_headcount_and_project_count_follow_ups_stay_counts():
    catalog, directory, projects, relationships = _people_catalog(with_relationships=True)
    directory_rel, project_rel = relationships
    headcount = _continue(
        catalog,
        "Employee headcount by department\nFollow-up: Show the top three.",
        StructuredMemory(
            metric_id="employee_count",
            aggregation="count",
            dataset_name=directory.dataset_name,
            source_table_id=str(directory.id),
            source_grain=f"{directory.name}.row count",
            relationship_ids=[directory_rel.id],
            group_by=["department"],
        ),
    )
    assert headcount.plan is not None
    assert headcount.plan.aggregations[0].function == "count"
    assert headcount.plan.aggregations[0].table_id == directory.id
    assert headcount.plan.limit == 3
    assert headcount.memory is not None
    assert headcount.memory.metric_id == "employee_count"
    assert headcount.memory.aggregation == "count"
    assert headcount.memory.relationship_ids == [directory_rel.id]
    validate_plan(headcount.plan, catalog)

    projects_follow = _continue(
        catalog,
        "Project counts by department\nFollow-up: Show the top three.",
        StructuredMemory(
            metric_id="project_count",
            aggregation="count",
            dataset_name=projects.dataset_name,
            source_table_id=str(projects.id),
            source_grain=f"{projects.name}.row count",
            relationship_ids=[project_rel.id],
            group_by=["department"],
        ),
    )
    assert projects_follow.plan is not None
    assert projects_follow.plan.aggregations[0].function == "count"
    assert projects_follow.plan.source.table_id == projects.id
    assert projects_follow.memory is not None
    assert projects_follow.memory.metric_id == "project_count"
    assert projects_follow.memory.aggregation == "count"
    validate_plan(projects_follow.plan, catalog)


def _continue(catalog, question, memory):
    outcome = interpret_cross_dataset(
        None,  # type: ignore[arg-type]
        uuid4(),
        question,
        catalog,
        memory=memory,
        started=0,
        timeout_ms=1000,
    )
    assert outcome is not None
    return outcome


def _invoice_memory(invoices: CatalogTable, relationship_id: str) -> StructuredMemory:
    return StructuredMemory(
        metric_id="invoice_total",
        dataset_name=invoices.dataset_name,
        source_table_id=str(invoices.id),
        source_grain=f"{invoices.name}.total_amount",
        relationship_ids=[relationship_id],
        join_summary="vendor_id -> vendor_id (many_to_one)",
        aggregation="sum",
        group_by=["vendor"],
        result_limit=40,
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
        period_label="2024",
        filters=[MemoryFilter(kind="status", operator="eq", value="Paid")],
        valuation_purpose="informational",
    )


def _id(table: CatalogTable, name: str):
    return next(column.id for column in table.columns if column.source_name == name)


def _column(table_id, name, inferred, role, ordinal):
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
        distinct_count=4,
        duplicate_count=0,
    )


def _table(name, dataset_name, columns, domain):
    return CatalogTable(
        id=columns[0].table_id,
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
        suggested_domain=domain,
        domain_confidence=0.9,
        columns=tuple(columns),
    )


def _link(left: CatalogTable, left_name: str, right: CatalogTable, right_name: str, *, cardinality="many_to_one", safe=True):
    return CatalogRelationship(
        id=str(uuid4()),
        left_dataset_id=left.dataset_id,
        left_table_id=left.id,
        left_table_name=left.name,
        left_column_id=_id(left, left_name),
        left_column_name=left_name,
        right_dataset_id=right.dataset_id,
        right_table_id=right.id,
        right_table_name=right.name,
        right_column_id=_id(right, right_name),
        right_column_name=right_name,
        semantic_role="business_key",
        cardinality=cardinality,
        right_is_unique=cardinality in {"many_to_one", "one_to_one"},
        safe_for_aggregation=safe,
    )


def _money_catalog(*, include_date=True, cardinality="many_to_one", safe=True, reversed_edge=False):
    invoice_id = uuid4()
    order_id = uuid4()
    vendor_id = uuid4()
    invoice_columns = [
        _column(invoice_id, "invoice_number", "string", "invoice_number", 0),
        _column(invoice_id, "po_number", "string", "purchase_order_id", 1),
        _column(invoice_id, "vendor_id", "string", "vendor_id", 2),
        _column(invoice_id, "total_amount", "decimal", "amount", 3),
        _column(invoice_id, "currency", "string", "currency", 4),
        _column(invoice_id, "payment_status", "string", "payment_status", 5),
        _column(invoice_id, "department", "string", "department", 6),
        _column(invoice_id, "balance_due", "decimal", "amount", 7),
    ]
    if include_date:
        invoice_columns.append(_column(invoice_id, "invoice_date", "date", "invoice_date", 8))
    invoices = _table("invoices", "invoices", invoice_columns, "invoices")
    orders = _table(
        "purchase_orders",
        "purchase_orders",
        [
            _column(order_id, "po_number", "string", "purchase_order_id", 0),
            _column(order_id, "vendor_id", "string", "vendor_id", 1),
            _column(order_id, "total_amount", "decimal", "amount", 2),
            _column(order_id, "currency", "string", "currency", 3),
        ],
        "purchase_orders",
    )
    vendors = _table(
        "vendor_master",
        "vendor_master",
        [
            _column(vendor_id, "vendor_id", "string", "vendor_id", 0),
            _column(vendor_id, "legal_name", "string", "vendor_name", 1),
        ],
        "vendors",
    )
    if reversed_edge:
        relationship = _link(vendors, "vendor_id", invoices, "vendor_id", cardinality=cardinality, safe=safe)
    else:
        relationship = _link(invoices, "vendor_id", vendors, "vendor_id", cardinality=cardinality, safe=safe)
    order_relationship = _link(orders, "vendor_id", vendors, "vendor_id")
    catalog = WorkspaceCatalog(
        tables=(invoices, orders, vendors),
        relationships=(relationship, order_relationship),
    )
    return catalog, invoices, orders, relationship


def _people_catalog(*, with_relationships=False):
    directory_id = uuid4()
    project_id = uuid4()
    department_id = uuid4()
    directory = _table(
        "employee_directory",
        "employee_directory",
        [
            _column(directory_id, "employee_id", "string", "employee_id", 0),
            _column(directory_id, "employee_name", "string", "employee_name", 1),
            _column(directory_id, "department", "string", "department", 2),
        ],
        "employees",
    )
    projects = _table(
        "project_register",
        "project_register",
        [
            _column(project_id, "project_id", "string", "project_id", 0),
            _column(project_id, "project_name", "string", "project_name", 1),
            _column(project_id, "department", "string", "department", 2),
            _column(project_id, "start_date", "date", "project_start_date", 3),
            _column(project_id, "end_date", "date", "project_end_date", 4),
        ],
        "projects",
    )
    departments = _table(
        "department_master",
        "department_master",
        [
            _column(department_id, "department_id", "string", "department_id", 0),
            _column(department_id, "department", "string", "department", 1),
        ],
        "departments",
    )
    directory_rel = _link(directory, "department", departments, "department")
    project_rel = _link(projects, "department", departments, "department")
    catalog = WorkspaceCatalog(
        tables=(directory, projects, departments),
        relationships=(directory_rel, project_rel),
    )
    if with_relationships:
        return catalog, directory, projects, (directory_rel, project_rel)
    return catalog, directory, projects, departments
