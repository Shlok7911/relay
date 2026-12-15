"""Deterministic cross-dataset questions.

The model may suggest intent elsewhere. This module only executes joins that
already exist as approved catalog relationships, and it abstains when a safe
grain cannot be proven.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from relay.core.config import get_settings
from relay.schemas.structured_query import ExecutionMetadataView, StructuredQueryResponse
from relay.structured.query.catalog import CatalogColumn, CatalogRelationship, CatalogTable, WorkspaceCatalog
from relay.structured.query.continuity import FollowUpDelta, MemoryFilter, StructuredMemory, TimeGrain, parse_follow_up
from relay.structured.query.executor import QueryExecutionError, execute_validated_plan
from relay.structured.query.plan import (
    AggregationSpec,
    ColumnSelection,
    DateRangeFilter,
    FilterCondition,
    FilterGroup,
    JoinSpec,
    SortSpec,
    StructuredQueryPlan,
    TableRef,
)
from relay.structured.query.validate import PlanValidationError, validate_plan
from relay.structured.relationships.evidence import family_for
from relay.structured.relationships.graph import find_paths
from relay.structured.relationships.store import graph_from_catalog

_INVOICE = re.compile(r"\binvoices?\b", re.IGNORECASE)
_PAYMENT = re.compile(r"\bpayments?\b", re.IGNORECASE)
_PO = re.compile(r"\bpurchase\s+orders?\b|\bpos\b|\bpo\s+numbers?\b", re.IGNORECASE)
_LINK = re.compile(
    r"\b(corresponding|without|with\s+no|matched|matching|multiple|against|linked|relationship|unpaid)\b",
    re.IGNORECASE,
)
_EMPLOYEE = re.compile(r"\bemployees?\b", re.IGNORECASE)
_EXPENSE = re.compile(r"\b(expenses?|expenditure|spend(?:ing)?)\b", re.IGNORECASE)
_DEPARTMENT = re.compile(r"\bdepartments?\b", re.IGNORECASE)
_PROJECT = re.compile(r"\bprojects?\b", re.IGNORECASE)
_PER_EMPLOYEE = re.compile(r"\bper\s+employee\b", re.IGNORECASE)
_OUTSTANDING = re.compile(r"\b(outstanding|balance\s+due|unpaid\s+balance)\b", re.IGNORECASE)
_PROJECT_LINK = re.compile(r"\b(linked|transactions?|from\s+expenses)\b", re.IGNORECASE)
_MULTIPLE = re.compile(r"\bmultiple\b", re.IGNORECASE)
_WITHOUT = re.compile(r"\bwithout\b", re.IGNORECASE)


@dataclass
class CrossOutcome:
    response: StructuredQueryResponse | None = None
    plan: StructuredQueryPlan | None = None
    memory: StructuredMemory | None = None
    scope: str = "cross_dataset"
    grounded: bool = False


def interpret_cross_dataset(
    session: Session,
    workspace_id: UUID,
    question: str,
    catalog: WorkspaceCatalog,
    *,
    memory: StructuredMemory | None,
    started: float,
    timeout_ms: int,
) -> CrossOutcome | None:
    text = question.strip()
    if memory is not None and memory.relationship_ids:
        replay = _replay(text, catalog, memory, started, timeout_ms)
        if replay is not None:
            return replay
    clause = _follow_clause(text)
    if not clause:
        return None
    # Expense "by project" / "those projects" can use the fact table's own project key.
    # That is not a join — leave it to single-dataset intelligence. Do not short-circuit
    # purchase-order or invoice questions that still need interpret_business governance.
    if _same_table_project_group(clause) and not (_PO.search(clause) or _INVOICE.search(clause)):
        return None
    if _payment_question(clause):
        return _payments(clause, catalog, started, timeout_ms)
    if _invoice_po_question(clause):
        return _invoice_purchase_orders(session, workspace_id, clause, catalog, started, timeout_ms)
    if _PER_EMPLOYEE.search(clause) and _EXPENSE.search(clause) and _DEPARTMENT.search(clause):
        return _expenditure_per_employee(session, workspace_id, clause, catalog, started, timeout_ms)
    if _EMPLOYEE.search(clause) and _EXPENSE.search(clause) and not _DEPARTMENT.search(clause):
        return _expense_by_employee(clause, catalog, started, timeout_ms)
    if _PROJECT.search(clause) and _EXPENSE.search(clause) and _PROJECT_LINK.search(clause):
        return _expenses_by_project(clause, catalog, started, timeout_ms)
    from relay.structured.relationships.business import interpret_business

    return interpret_business(
        session,
        workspace_id,
        text,
        catalog,
        started=started,
        timeout_ms=timeout_ms,
    )


def _follow_clause(text: str) -> str:
    if "\nUser clarification:" in text:
        return ""
    if "\nFollow-up:" in text:
        return text.split("\nFollow-up:", 1)[1].strip()
    return text


def _same_table_project_group(text: str) -> bool:
    """True when the project breakdown can use the current table's own project key."""

    if re.search(r"\b(?:linked|join|joining|project register|project name)\b", text, re.IGNORECASE):
        return False
    if re.search(r"\b(?:those|these) projects\b", text, re.IGNORECASE):
        return True
    return re.search(r"\b(?:by|per)\s+projects?\b|\bgrouped by project(?:_id)?\b", text, re.IGNORECASE) is not None


def _payment_question(text: str) -> bool:
    return bool(_INVOICE.search(text) and _PAYMENT.search(text) and (_LINK.search(text) or _OUTSTANDING.search(text) or _MULTIPLE.search(text)))


def _invoice_po_question(text: str) -> bool:
    return bool(_INVOICE.search(text) and _PO.search(text) and _LINK.search(text))


def _payments(text: str, catalog: WorkspaceCatalog, started: float, timeout_ms: int) -> CrossOutcome:
    if _has_payment_ledger(catalog):
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed",
                message=(
                    "A payment ledger is present, but Relay will only relate it to invoices through an "
                    "approved relationship. Approve that relationship before asking for payment matches."
                ),
            )
        )
    if _OUTSTANDING.search(text):
        column = _find_column(catalog, {"balance_due"})
        if column is None:
            return CrossOutcome(
                response=_message(
                    text,
                    catalog,
                    started,
                    timeout_ms,
                    status="unsupported",
                    message=(
                        "Outstanding balance is not defined. There is no payment ledger, and no invoice "
                        "column records balance due."
                    ),
                )
            )
        table, balance = column
        plan = StructuredQueryPlan(
            interpreted_intent=(
                "Sum invoice balance_due from the invoice source. This is the source balance column, "
                "not a balance calculated from a payment ledger."
            ),
            source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
            aggregations=[
                AggregationSpec(function="sum", table_id=table.id, column_id=balance.id, alias="balance_due")
            ],
            limit=50,
        )
        return CrossOutcome(
            plan=plan,
            memory=StructuredMemory(
                metric_id="invoice_total",
                dataset_name=table.dataset_name,
                source_table_id=str(table.id),
                source_grain="invoice_balance_due",
                aggregation="sum",
            ),
        )
    return CrossOutcome(
        response=_message(
            text,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=(
                "Invoices cannot be matched to payments. The workspace has invoice attributes such as "
                "payment status or amount paid, but no payment table with one row per payment. "
                "Multiple payments against one invoice cannot be counted, and invoice totals will not "
                "be joined to a payment grain that does not exist."
            ),
        )
    )


def _invoice_purchase_orders(
    session: Session,
    workspace_id: UUID,
    text: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
) -> CrossOutcome:
    invoices = _tables_with_family(catalog, "purchase_order", prefer_domain="invoices")
    orders = _tables_with_family(catalog, "purchase_order", prefer_domain="purchase_orders")
    if not invoices or not orders:
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="unsupported",
                message="Invoice and purchase-order keys are not both available, so they cannot be matched.",
            )
        )
    paths = find_paths(
        graph_from_catalog(catalog),
        {table.id for table in invoices},
        {table.id for table in orders},
        max_edges=get_settings().relationship_max_edges,
    )
    if paths.status == "ambiguous":
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed",
                message=paths.message,
                options=tuple(
                    f"{edge.left_column_name} = {edge.right_column_name}"
                    for path in paths.paths
                    for edge in path
                ),
            )
        )
    if paths.status != "found" or not paths.paths or not paths.paths[0]:
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed",
                message=(
                    "No approved relationship links invoices to purchase orders. "
                    "Discover and approve the purchase-order key before matching them. "
                    + paths.message
                ),
            )
        )
    edge = paths.paths[0][0]
    relationship = next(rel for rel in catalog.relationships if rel.id == edge.id)
    invoice_table = _table(catalog, relationship.left_table_id)
    order_table = _table(catalog, relationship.right_table_id)
    if invoice_table is None or order_table is None:
        invoice_table = _table(catalog, relationship.right_table_id)
        order_table = _table(catalog, relationship.left_table_id)
    if invoice_table is None or order_table is None:
        return CrossOutcome(response=_message(text, catalog, started, timeout_ms, status="unsupported", message=paths.message))
    # Count invoices per purchase-order key on the invoice grain. Do not sum purchase-order amounts.
    if _MULTIPLE.search(text):
        key = invoice_table.column_by_id(relationship.left_column_id) or invoice_table.column_by_id(
            relationship.right_column_id
        )
        if key is None:
            key = _family_column(invoice_table, "purchase_order")
        if key is None:
            return CrossOutcome(
                response=_message(
                    text,
                    catalog,
                    started,
                    timeout_ms,
                    status="unsupported",
                    message="The invoice table has no purchase-order key to group on.",
                )
            )
        plan = StructuredQueryPlan(
            interpreted_intent=(
                "Count invoices per purchase-order key on the invoice grain. "
                "Purchase-order amounts are not summed."
            ),
            source=TableRef(dataset_id=invoice_table.dataset_id, table_id=invoice_table.id),
            select=[ColumnSelection(table_id=invoice_table.id, column_id=key.id, alias="po_number")],
            aggregations=[AggregationSpec(function="count", table_id=invoice_table.id, alias="invoice_count")],
            group_by=[ColumnSelection(table_id=invoice_table.id, column_id=key.id, alias="po_number")],
            sort=[SortSpec(target="invoice_count", direction="desc")],
            limit=50,
        )
        return CrossOutcome(
            plan=plan,
            memory=_memory(invoice_table, relationship, "invoice_count_per_purchase_order", "invoice_total"),
        )
    return _match_keys(
        session,
        workspace_id,
        text,
        catalog,
        started,
        timeout_ms,
        left=order_table if order_table.suggested_domain == "purchase_orders" else invoice_table,
        right=invoice_table if order_table.suggested_domain == "purchase_orders" else order_table,
        relationship=relationship,
        missing=_WITHOUT.search(text),
        left_label="purchase orders" if order_table.suggested_domain == "purchase_orders" else "invoices",
    )


def _match_keys(
    session: Session,
    workspace_id: UUID,
    text: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
    *,
    left: CatalogTable,
    right: CatalogTable,
    relationship: CatalogRelationship,
    missing: bool,
    left_label: str,
) -> CrossOutcome:
    left_col = left.column_by_id(relationship.left_column_id) or left.column_by_id(relationship.right_column_id)
    right_col = right.column_by_id(relationship.right_column_id) or right.column_by_id(relationship.left_column_id)
    if left_col is None or right_col is None:
        return CrossOutcome(
            response=_message(text, catalog, started, timeout_ms, status="unsupported", message="The approved join keys are not on the current tables.")
        )
    left_keys = _key_set(session, workspace_id, left, left_col)
    right_keys = _key_set(session, workspace_id, right, right_col)
    if left_keys is None or right_keys is None:
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="unsupported",
                message="The key lists were truncated at the query limit, so a match would be incomplete.",
            )
        )
    chosen = sorted(left_keys - right_keys) if missing else sorted(left_keys & right_keys)
    verb = "without a matching invoice" if missing else "with at least one matching invoice"
    rows = [{"key": key} for key in chosen[:50]]
    answer = (
        f"{len(chosen)} {left_label} are {verb} on {left_col.source_name}. "
        "Amounts were not summed across the two grains."
    )
    response = _message(text, catalog, started, timeout_ms, status="answered", message=answer)
    response = response.model_copy(
        update={
            "rows": rows,
            "row_count": len(rows),
            "columns": [{"key": "key", "label": left_col.source_name, "data_type": "string"}],
            "query_scope": "cross_dataset",
            "continuity": _memory(left, relationship, "key_match", "purchase_order_total"),
        }
    )
    return CrossOutcome(response=response)


def _expenditure_per_employee(
    session: Session,
    workspace_id: UUID,
    text: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
) -> CrossOutcome:
    expenses = _tables_with_family(catalog, "department_name", prefer_domain="expenses")
    employees = _tables_with_family(catalog, "department_name", prefer_domain="employees")
    if not expenses or not employees:
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="unsupported",
                message="Department expenditure per employee needs both an expense amount and an employee department.",
            )
        )
    paths = find_paths(
        graph_from_catalog(catalog),
        {table.id for table in expenses},
        {table.id for table in employees},
        max_edges=get_settings().relationship_max_edges,
    )
    if paths.status != "found":
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed",
                message=(
                    "Department expenditure per employee needs an approved department relationship. "
                    "The two metrics stay separate until that relationship is approved. "
                    + paths.message
                ),
            )
        )
    expense = expenses[0]
    people = employees[0]
    amount = _amount_column(expense)
    dept_expense = _family_column(expense, "department_name")
    dept_people = _family_column(people, "department_name")
    if amount is None or dept_expense is None or dept_people is None:
        return CrossOutcome(
            response=_message(text, catalog, started, timeout_ms, status="unsupported", message="The department or amount columns are missing.")
        )
    try:
        spend_rows = _grouped_sum(session, workspace_id, expense, dept_expense, amount)
        count_rows = _grouped_count(session, workspace_id, people, dept_people)
    except (PlanValidationError, QueryExecutionError) as exc:
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed" if getattr(exc, "clarification", False) else "unsupported",
                message=exc.message,
            )
        )
    counts = {str(row.get("group") or ""): int(row.get("record_count") or 0) for row in count_rows}
    rows = []
    for row in spend_rows:
        department = str(row.get("group") or "")
        spent = _decimal(row.get("total_amount"))
        headcount = counts.get(department, 0)
        per = (spent / Decimal(headcount)).quantize(Decimal("0.01")) if headcount and spent is not None else None
        rows.append(
            {
                "department": department,
                "transaction_expenditure": str(spent) if spent is not None else None,
                "employee_count": headcount,
                "expenditure_per_employee": str(per) if per is not None else None,
            }
        )
    answer = (
        "Transaction expenditure is summed from expense rows. Employee count is counted from the employee "
        "dataset. Expenditure per employee divides those two department totals. Expense rows were not joined "
        "to employees, so headcount is not multiplied by expense activity."
    )
    relationship = next(rel for rel in catalog.relationships if rel.id == paths.paths[0][0].id)
    response = _message(text, catalog, started, timeout_ms, status="answered", message=answer)
    return CrossOutcome(
        response=response.model_copy(
            update={
                "rows": rows,
                "row_count": len(rows),
                "query_scope": "cross_dataset",
                "continuity": _memory(expense, relationship, "department_expenditure_per_employee", "transaction_expenditure"),
            }
        )
    )


def _expense_by_employee(text: str, catalog: WorkspaceCatalog, started: float, timeout_ms: int) -> CrossOutcome:
    expense_tables = [table for table in catalog.tables if table.suggested_domain == "expenses" or "expense" in table.name.lower()]
    linked = False
    for table in expense_tables:
        if any(family_for(source_name=column.source_name, semantic_role=column.semantic_role) == "employee" for column in table.columns):
            linked = True
    if not linked:
        paths = find_paths(
            graph_from_catalog(catalog),
            {table.id for table in expense_tables},
            {table.id for table in catalog.tables if table.suggested_domain == "employees"},
            max_edges=get_settings().relationship_max_edges,
        )
        linked = paths.status == "found"
    if linked:
        return None  # A real employee key exists; leave the normal planner to use the approved edge.
    return CrossOutcome(
        response=_message(
            text,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=(
                "Expense activity cannot be attributed to employees. The expense data has no employee key, "
                "and no approved relationship links expenses to the employee directory."
            ),
        )
    )


def _expenses_by_project(text: str, catalog: WorkspaceCatalog, started: float, timeout_ms: int) -> CrossOutcome | None:
    if re.search(r"\bproject\s+(?:expenditure|spend)", text, re.IGNORECASE) and not _PROJECT_LINK.search(text):
        return None
    expenses = _tables_with_family(catalog, "project", prefer_domain="expenses")
    projects = _tables_with_family(catalog, "project", prefer_domain="projects")
    if not expenses or not projects:
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="unsupported",
                message="Project-linked expenses need both a project register and an expense project key.",
            )
        )
    paths = find_paths(
        graph_from_catalog(catalog),
        {table.id for table in expenses},
        {table.id for table in projects},
        max_edges=get_settings().relationship_max_edges,
    )
    if paths.status == "ambiguous":
        return CrossOutcome(
            response=_message(text, catalog, started, timeout_ms, status="clarification_needed", message=paths.message)
        )
    if paths.status != "found" or not paths.paths[0]:
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed",
                message="No approved project relationship links expense transactions to projects. " + paths.message,
            )
        )
    relationship = next(rel for rel in catalog.relationships if rel.id == paths.paths[0][0].id)
    fact = _table(catalog, relationship.left_table_id)
    dimension = _table(catalog, relationship.right_table_id)
    if fact is None or dimension is None:
        return None
    amount = _amount_column(fact)
    name = _named_column(dimension, {"project_name", "project"})
    if amount is None:
        return CrossOutcome(
            response=_message(text, catalog, started, timeout_ms, status="unsupported", message="The expense table has no amount column.")
        )
    selections = []
    group = []
    if name is not None:
        selections.append(ColumnSelection(table_id=dimension.id, column_id=name.id, alias="project"))
        group.append(ColumnSelection(table_id=dimension.id, column_id=name.id, alias="project"))
    plan = StructuredQueryPlan(
        interpreted_intent=(
            "Sum expense transaction amounts by project using the approved project key. "
            "Project-register actual expenditure is a different metric and is not added in."
        ),
        source=TableRef(dataset_id=fact.dataset_id, table_id=fact.id),
        joins=[
            JoinSpec(
                left_table_id=relationship.left_table_id,
                left_column_id=relationship.left_column_id,
                right_dataset_id=relationship.right_dataset_id,
                right_table_id=relationship.right_table_id,
                right_column_id=relationship.right_column_id,
                join_type="left",
            )
        ],
        select=selections,
        aggregations=[AggregationSpec(function="sum", table_id=fact.id, column_id=amount.id, alias="total_amount")],
        group_by=group,
        sort=[SortSpec(target="total_amount", direction="desc")],
        limit=50,
    )
    return CrossOutcome(plan=plan, memory=_memory(fact, relationship, "expense_by_project", "transaction_expenditure"))


_FILTER_NAMES = {
    "department": {"department", "department_name"},
    "vendor": {"legal_name", "vendor_name", "vendor"},
    "currency": {"currency", "currency_code"},
    "status": {"payment_status", "status"},
    "amount": {"total_amount", "amount"},
}
_GROUP_NAMES = {
    "vendor": {"legal_name", "vendor_name", "vendor"},
    "project": {"project_name", "project"},
    "department": {"department", "department_name"},
    "period": {"period"},
}
_ROUTE_METRICS = {
    "Purchase order totals": "purchase_order_total",
    "Invoice totals by project": "invoice_total",
    "Invoice totals by vendor": "invoice_total",
    "Employee headcount by department": "employee_count",
    "Project counts by department": "project_count",
}


def _follow_clause(text: str) -> str:
    if "\nFollow-up:" in text:
        return text.split("\nFollow-up:", 1)[1].strip()
    return text.strip()


def _replay(text: str, catalog: WorkspaceCatalog, memory: StructuredMemory, started: float, timeout_ms: int) -> CrossOutcome | None:
    """Reapply a follow-up onto the previous approved path. Carried ids are rechecked."""

    follow = _follow_clause(text)
    delta = parse_follow_up(follow, today=date.today())
    if not delta.recognized:
        return None
    refused = _carried_relationship_block(text, catalog, memory, started, timeout_ms)
    if refused is not None:
        return refused
    if delta.ambiguous:
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed",
                message=delta.ambiguous or "Which metric should I continue?",
                options=delta.options,
            )
        )
    conflict = _different_metric(follow, memory)
    if conflict is not None:
        return CrossOutcome(
            response=_message(text, catalog, started, timeout_ms, status="clarification_needed", message=conflict)
        )
    source = _table(catalog, UUID(memory.source_table_id)) if memory.source_table_id else None
    if source is None and memory.relationship_ids:
        first = next(rel for rel in catalog.relationships if rel.id == memory.relationship_ids[0])
        source = _table(catalog, first.left_table_id)
    if source is None:
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed",
                message="The previous dataset is no longer queryable. The metric was not changed.",
            )
        )
    path = _carried_joins(catalog, memory, source)
    if isinstance(path, str):
        return CrossOutcome(
            response=_message(text, catalog, started, timeout_ms, status="clarification_needed", message=path)
        )
    joins, tables = path
    limit = delta.result_limit or memory.result_limit or 50
    group_names = list(memory.group_by)
    if delta.replace_group is not None:
        group_names = list(delta.replace_group)
    elif delta.add_group:
        group_names.extend(delta.add_group)
    group_names = list(dict.fromkeys(group_names))
    period_start = delta.period_start if delta.replace_period else memory.period_start
    period_end = delta.period_end if delta.replace_period else memory.period_end
    period_label = delta.period_label if delta.replace_period else memory.period_label
    grain = delta.grain or memory.grain
    filters = _merged_filters(memory, delta)
    built = _replay_plan(
        text,
        catalog,
        memory,
        source,
        tables,
        joins,
        group_names,
        filters,
        period_start,
        period_end,
        limit,
        started,
        timeout_ms,
        grain=grain,
    )
    if isinstance(built, CrossOutcome):
        return built
    plan = built
    updated = memory.model_copy(
        update={
            "group_by": group_names,
            "result_limit": limit,
            "period_start": period_start,
            "period_end": period_end,
            "period_label": period_label,
            "filters": filters,
            "grain": grain,
            "reporting_currency": memory.reporting_currency,
            "valuation_purpose": memory.valuation_purpose,
        }
    )
    return CrossOutcome(plan=plan, memory=updated, grounded=True)


def _carried_relationship_block(
    text: str,
    catalog: WorkspaceCatalog,
    memory: StructuredMemory,
    started: float,
    timeout_ms: int,
) -> CrossOutcome | None:
    known = {rel.id for rel in catalog.relationships}
    if any(item not in known for item in memory.relationship_ids):
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed",
                message=(
                    "The relationship used for the previous answer is no longer approved for the current "
                    "dataset versions. Revalidate it before continuing. The metric and currency were not changed."
                ),
            )
        )
    return None


def _different_metric(follow: str, memory: StructuredMemory) -> str | None:
    from relay.structured.relationships.business import route_label

    label = route_label(follow)
    if label is not None and _ROUTE_METRICS.get(label) != memory.metric_id:
        return (
            f"The follow-up asks for {label}, which is not the previous {memory.metric_id} query. "
            "The previous metric, datasets, grouping, filters, currency, and period were not changed, "
            "and no new query ran. Ask for that as a separate question if you want it."
        )
    if memory.metric_id == "invoice_total" and re.search(r"\bpurchase\s+orders?\b", follow, re.IGNORECASE):
        return (
            "The follow-up names purchase orders, but the previous answer is an invoice total. "
            "Invoice totals were not replaced with purchase-order totals, and no new query ran."
        )
    asked = parse_follow_up(follow, today=date.today())
    if asked.new_metric and asked.new_metric != memory.metric_id:
        return (
            f"The follow-up names a different metric from {memory.metric_id}. "
            "The previous metric was not changed, and no new query ran."
        )
    if asked.reporting_currency and asked.reporting_currency != memory.reporting_currency:
        return (
            "This follow-up does not convert currency or combine currency codes. "
            f"The previous {memory.metric_id} result stays in its source currency. No new total was calculated."
        )
    return None


def _carried_joins(
    catalog: WorkspaceCatalog,
    memory: StructuredMemory,
    source: CatalogTable,
) -> tuple[list[JoinSpec], list[CatalogTable]] | str:
    joins: list[JoinSpec] = []
    tables = [source]
    node = source.id
    for rel_id in memory.relationship_ids:
        relationship = next(rel for rel in catalog.relationships if rel.id == rel_id)
        if relationship.cardinality not in {"many_to_one", "one_to_one"} or not relationship.safe_for_aggregation:
            return (
                "The relationship used for the previous answer can multiply rows, so it was not reused. "
                "The metric and currency were not changed."
            )
        if relationship.left_table_id != node:
            return (
                "The approved relationship does not run from the previous fact table, so it was not reversed or reused. "
                "The metric and currency were not changed."
            )
        joins.append(
            JoinSpec(
                left_table_id=relationship.left_table_id,
                left_column_id=relationship.left_column_id,
                right_dataset_id=relationship.right_dataset_id,
                right_table_id=relationship.right_table_id,
                right_column_id=relationship.right_column_id,
                join_type="left",
            )
        )
        node = relationship.right_table_id
        table = _table(catalog, node)
        if table is None:
            return "The dimension dataset in the previous path is no longer queryable. The metric was not changed."
        tables.append(table)
    return joins, tables


def _merged_filters(memory: StructuredMemory, delta: FollowUpDelta) -> list[MemoryFilter]:
    found: dict[str, MemoryFilter] = {item.kind: item for item in memory.filters}
    for kind, operator, value in delta.filters:
        found[kind] = MemoryFilter(kind=kind, operator=operator, value=value)
    return list(found.values())


def _replay_plan(
    text: str,
    catalog: WorkspaceCatalog,
    memory: StructuredMemory,
    source: CatalogTable,
    tables: list[CatalogTable],
    joins: list[JoinSpec],
    group_names: list[str],
    filters: list[MemoryFilter],
    period_start: date | None,
    period_end: date | None,
    limit: int,
    started: float,
    timeout_ms: int,
    grain: TimeGrain | None = None,
) -> StructuredQueryPlan | CrossOutcome:
    selections: list[ColumnSelection] = []
    for name in group_names:
        found = _find_named(tables, {name, f"{name}_name"} | _GROUP_NAMES.get(name, set()))
        if found is None:
            return CrossOutcome(
                response=_message(
                    text,
                    catalog,
                    started,
                    timeout_ms,
                    status="clarification_needed",
                    message=(
                        f"I can keep the previous {memory.source_grain or memory.metric_id} result, but "
                        f"{name} is not a column on that grain. I did not switch metrics or currency."
                    ),
                )
            )
        table_for, column = found
        selections.append(ColumnSelection(table_id=table_for.id, column_id=column.id, alias=name))
    if grain:
        dates = [column for column in source.columns if column.is_temporal]
        if len(dates) != 1:
            return CrossOutcome(
                response=_message(
                    text,
                    catalog,
                    started,
                    timeout_ms,
                    status="clarification_needed",
                    message=(
                        f"The follow-up asks for a {grain} breakdown, but {source.dataset_name} "
                        "does not have one date column. The metric and grouping were not changed, and no query ran."
                    ),
                )
            )
        selections.append(
            ColumnSelection(table_id=source.id, column_id=dates[0].id, alias="period", time_grain=grain)
        )
    counting = memory.aggregation == "count"
    currency = _named_column(source, {"currency", "currency_code"})
    if not counting and currency is not None and all(item.column_id != currency.id for item in selections):
        selections.append(ColumnSelection(table_id=source.id, column_id=currency.id, alias="currency_code"))
    preferred = memory.source_grain.split(".")[-1] if memory.source_grain and "." in memory.source_grain else None
    amount = _named_column(source, {preferred}) if preferred else None
    if amount is None or not amount.is_numeric:
        amount = _amount_column(source)
    if amount is None and not counting:
        return CrossOutcome(
            response=_message(
                text,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed",
                message=(
                    f"The previous {memory.metric_id} amount is no longer on {source.dataset_name}. "
                    "The metric was not changed and no query ran."
                ),
            )
        )
    date_ranges: list[DateRangeFilter] = []
    if period_start is not None or period_end is not None:
        dates = [column for column in source.columns if column.is_temporal]
        if len(dates) != 1:
            return CrossOutcome(
                response=_message(
                    text,
                    catalog,
                    started,
                    timeout_ms,
                    status="clarification_needed",
                    message=(
                        f"The previous {memory.metric_id} period cannot be applied because "
                        f"{source.dataset_name} does not have one date column. "
                        "The metric was not changed and no query ran."
                    ),
                )
            )
        date_ranges.append(
            DateRangeFilter(table_id=source.id, column_id=dates[0].id, start=period_start, end=period_end)
        )
    conditions: list[FilterCondition] = []
    for item in filters:
        found = _find_named(tables, _FILTER_NAMES.get(item.kind, {item.kind}))
        if found is None or item.operator not in {"eq", "neq", "gt", "gte", "lt", "lte", "in"}:
            return CrossOutcome(
                response=_message(
                    text,
                    catalog,
                    started,
                    timeout_ms,
                    status="clarification_needed",
                    message=(
                        f"The previous {item.kind} filter cannot be applied on this grain. "
                        "The metric was not changed and no query ran."
                    ),
                )
            )
        table_for, column = found
        if item.operator == "in":
            conditions.append(
                FilterCondition(
                    table_id=table_for.id,
                    column_id=column.id,
                    operator="in",
                    values=[part.strip() for part in item.value.split("|") if part.strip()],
                )
            )
        else:
            conditions.append(
                FilterCondition(
                    table_id=table_for.id,
                    column_id=column.id,
                    operator=item.operator,  # type: ignore[arg-type]
                    value=item.value,
                )
            )
    path = _path_text(catalog, joins)
    intent = (
        f"Continue {memory.metric_id} on {source.dataset_name} at grain {memory.source_grain or source.name}. "
        f"Approved path: {path}. Limit {limit}. "
        "Source currency stays grouped and is not converted."
    )
    return StructuredQueryPlan(
        interpreted_intent=intent[:500],
        source=TableRef(dataset_id=source.dataset_id, table_id=source.id),
        joins=joins,
        select=selections,
        aggregations=[
            AggregationSpec(function="count", table_id=source.id, alias="record_count")
            if counting or amount is None
            else AggregationSpec(function="sum", table_id=source.id, column_id=amount.id, alias="total_amount")
        ],
        filters=FilterGroup(conditions=conditions) if conditions else None,
        date_ranges=date_ranges,
        group_by=list(selections),
        sort=[SortSpec(target="record_count" if counting else "total_amount", direction="desc")],
        limit=min(limit, 200),
    )


def _path_text(catalog: WorkspaceCatalog, joins: list[JoinSpec]) -> str:
    parts = []
    for join in joins:
        relationship = next(
            (
                item
                for item in catalog.relationships
                if item.left_column_id == join.left_column_id and item.right_column_id == join.right_column_id
            ),
            None,
        )
        if relationship is None:
            parts.append("approved relationship")
        else:
            parts.append(
                f"{relationship.left_column_name} -> {relationship.right_column_name} ({relationship.id})"
            )
    return "; ".join(parts) if parts else "none"


def _find_named(tables: list[CatalogTable], names: set[str]) -> tuple[CatalogTable, CatalogColumn] | None:
    for table in tables:
        column = _named_column(table, names)
        if column is not None:
            return table, column
    return None


def _has_payment_ledger(catalog: WorkspaceCatalog) -> bool:
    for table in catalog.tables:
        names = {column.source_name for column in table.columns}
        if table.suggested_domain == "payments":
            return True
        if "payment" in table.name.lower() and "amount" in names and (
            names & {"invoice_id", "invoice_number", "invoice_reference"}
        ):
            return True
    return False


def _tables_with_family(catalog: WorkspaceCatalog, family: str, *, prefer_domain: str) -> list[CatalogTable]:
    matched = []
    for table in catalog.tables:
        if any(family_for(source_name=column.source_name, semantic_role=column.semantic_role) == family for column in table.columns):
            matched.append(table)
    preferred = [table for table in matched if table.suggested_domain == prefer_domain or prefer_domain in table.name.lower()]
    return preferred or matched


def _family_column(table: CatalogTable, family: str) -> CatalogColumn | None:
    for column in table.columns:
        if family_for(source_name=column.source_name, semantic_role=column.semantic_role) == family:
            return column
    return None


def _find_column(catalog: WorkspaceCatalog, names: set[str]) -> tuple[CatalogTable, CatalogColumn] | None:
    for table in catalog.tables:
        column = _named_column(table, names)
        if column is not None:
            return table, column
    return None


def _named_column(table: CatalogTable, names: set[str]) -> CatalogColumn | None:
    for column in table.columns:
        if column.source_name.lower() in names:
            return column
    return None


def _amount_column(table: CatalogTable) -> CatalogColumn | None:
    for name in ("amount", "total_amount", "actual_expenditure"):
        column = _named_column(table, {name})
        if column is not None and column.semantic_role != "budget_amount":
            return column
    for column in table.columns:
        if column.semantic_role == "amount":
            return column
    return None


def _table(catalog: WorkspaceCatalog, table_id: UUID) -> CatalogTable | None:
    return catalog.table_by_id(table_id)


def _memory(table: CatalogTable, relationship: CatalogRelationship, grain: str, metric: str) -> StructuredMemory:
    return StructuredMemory(
        metric_id=metric,  # type: ignore[arg-type]
        dataset_name=table.dataset_name,
        source_table_id=str(table.id),
        source_grain=grain,
        relationship_ids=[relationship.id],
        join_summary=f"{relationship.left_column_name} -> {relationship.right_column_name} ({relationship.cardinality})",
        aggregation="sum",
    )


def _key_set(session: Session, workspace_id: UUID, table: CatalogTable, column: CatalogColumn) -> set[str] | None:
    plan = StructuredQueryPlan(
        interpreted_intent=f"List distinct {column.source_name} keys.",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=column.id, alias="key")],
        limit=200,
    )
    try:
        validated = validate_plan(plan, _single_table_catalog(table))
        result = execute_validated_plan(session, workspace_id, validated)
    except (PlanValidationError, QueryExecutionError):
        return None
    if result.truncated:
        return None
    return {str(row.get("key")).strip() for row in result.rows if str(row.get("key") or "").strip()}


def _grouped_sum(session, workspace_id, table, group, amount):
    plan = StructuredQueryPlan(
        interpreted_intent="Sum amount by department on the expense grain.",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=group.id, alias="group")],
        aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=amount.id, alias="total_amount")],
        group_by=[ColumnSelection(table_id=table.id, column_id=group.id, alias="group")],
        limit=200,
    )
    validated = validate_plan(plan, _single_table_catalog(table))
    result = execute_validated_plan(session, workspace_id, validated)
    return list(result.rows)


def _grouped_count(session, workspace_id, table, group):
    plan = StructuredQueryPlan(
        interpreted_intent="Count employees by department.",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=group.id, alias="group")],
        aggregations=[AggregationSpec(function="count", table_id=table.id, alias="record_count")],
        group_by=[ColumnSelection(table_id=table.id, column_id=group.id, alias="group")],
        limit=200,
    )
    validated = validate_plan(plan, _single_table_catalog(table))
    result = execute_validated_plan(session, workspace_id, validated)
    return list(result.rows)


def _single_table_catalog(table: CatalogTable) -> WorkspaceCatalog:
    return WorkspaceCatalog(tables=(table,))


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _message(
    question: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
    *,
    status: str,
    message: str,
    options: tuple[str, ...] = (),
) -> StructuredQueryResponse:
    from time import perf_counter

    scope = "cross_dataset"
    return StructuredQueryResponse(
        status=status,  # type: ignore[arg-type]
        question=question,
        interpreted_intent=message[:500],
        answer=message,
        clarification_question=message if status == "clarification_needed" else None,
        clarification_options=list(options)[:8],
        dataset_statuses=[],
        query_scope=scope,  # type: ignore[call-arg]
        execution=ExecutionMetadataView(
            duration_ms=round((perf_counter() - started) * 1000, 2),
            read_only=True,
            statement_timeout_ms=timeout_ms,
            row_limit=0,
            dataset_counts=catalog.status_counts(),
        ),
    )
