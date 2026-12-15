"""Cross-dataset business questions on approved relationships only.

The model does not choose joins. A path is executable only when the catalog
already contains a current, approved, non-stale relationship. Fact amounts are
aggregated on their own grain. Two fact tables are never summed from one joined
row set.
"""

from __future__ import annotations

import re
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from relay.core.config import get_settings
from relay.schemas.structured_query import DatasetSourceRefView
from relay.structured.query.catalog import CatalogColumn, CatalogRelationship, CatalogTable, WorkspaceCatalog
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.executor import QueryExecutionError, execute_validated_plan
from relay.structured.query.plan import (
    MAX_LIMIT,
    AggregationSpec,
    ColumnSelection,
    FilterCondition,
    FilterGroup,
    JoinSpec,
    SortSpec,
    StructuredQueryPlan,
    TableRef,
)
from relay.structured.query.validate import PlanValidationError, validate_plan
from relay.structured.relationships.graph import PathResult, find_paths
from relay.structured.relationships.questions import CrossOutcome, _message
from relay.structured.relationships.store import graph_from_catalog, list_relationships

_PO = re.compile(r"\bpurchase\s+orders?\b|\bpo\s+totals?\b", re.IGNORECASE)
_INVOICE = re.compile(r"\binvoices?\b", re.IGNORECASE)
_VENDOR = re.compile(r"\bvendors?\b", re.IGNORECASE)
_PROJECT = re.compile(r"\bprojects?\b", re.IGNORECASE)
_DEPARTMENT = re.compile(r"\bdepartments?\b", re.IGNORECASE)
_BY_VENDOR = re.compile(r"\b(?:by|per)\s+vendors?\b", re.IGNORECASE)
_BY_PROJECT = re.compile(r"\b(?:by|per)\s+projects?\b", re.IGNORECASE)
_BY_DEPARTMENT = re.compile(r"\b(?:by|per)\s+departments?\b", re.IGNORECASE)
_TOTAL = re.compile(r"\b(?:total|totals|value|sum|spend|spent)\b", re.IGNORECASE)
_COUNT = re.compile(r"\b(?:how many|count|number of|headcount)\b", re.IGNORECASE)
_HEADCOUNT = re.compile(r"\b(?:headcount|employee counts?|how many employees)\b", re.IGNORECASE)
_PROJECT_COUNT = re.compile(
    r"\b(?:project counts?|number of projects|how many projects|count of projects)\b",
    re.IGNORECASE,
)
_ALONGSIDE = re.compile(
    r"\b(?:alongside|side by side|compared with|comparison of|versus|vs\.?)\b",
    re.IGNORECASE,
)
_COMBINE = re.compile(r"\b(?:combined|into one|single total|add them|sum both|one expenditure)\b", re.IGNORECASE)
_JOIN = re.compile(r"\b(?:join|joining|joined)\b", re.IGNORECASE)
_JOIN_ON = re.compile(r"\bon\s+([a-z][a-z0-9_]*)\b", re.IGNORECASE)
_VALUATION = re.compile(r"\b(?:accounting|settlement|triangulat(?:e|ion|ing)?)\b", re.IGNORECASE)
_MIX_CURRENCY = re.compile(
    r"\b(?:across currencies|ignore currency|currencies together|one currency total)\b",
    re.IGNORECASE,
)
_CONTRACT = re.compile(r"\bannual[\s_]+contract(?:_value|\b)", re.IGNORECASE)
_TOP = re.compile(r"\btop\s+(\d+|three|five|ten)\b", re.IGNORECASE)
_TOP_WORDS = {"three": 3, "five": 5, "ten": 10}
_DROPPED_FILTER = re.compile(r"\b(?:only|excluding|except|paid|unpaid|convert(?:ed)?)\b", re.IGNORECASE)
def route_label(question: str) -> str | None:
    """Deterministic assistant label. None leaves routing to the existing metric layer."""

    text = question.strip()
    if not text or _VALUATION.search(text):
        if _VALUATION.search(text) and (_PO.search(text) or _INVOICE.search(text)):
            return "Cross-dataset financial query"
        return None
    if _both_facts(text) and (_ALONGSIDE.search(text) or _JOIN.search(text) or _COMBINE.search(text) or _TOTAL.search(text)):
        return "Cross-dataset purchase order and invoice totals"
    if _PO.search(text) and (_TOTAL.search(text) or _COUNT.search(text) or _BY_VENDOR.search(text) or _BY_PROJECT.search(text)):
        return "Purchase order totals"
    if _INVOICE.search(text) and _BY_PROJECT.search(text):
        return "Invoice totals by project"
    if _HEADCOUNT.search(text) and _BY_DEPARTMENT.search(text):
        return "Employee headcount by department"
    if _PROJECT_COUNT.search(text) and _BY_DEPARTMENT.search(text):
        return "Project counts by department"
    if _INVOICE.search(text) and _BY_VENDOR.search(text):
        return "Invoice totals by vendor"
    return None


def combination_decision(question: str) -> str | None:
    """How two fact metrics may be returned. ``refuse`` never builds a joined sum."""

    text = question.strip()
    if not _both_facts(text):
        return None
    if _VALUATION.search(text) or _MIX_CURRENCY.search(text) or _COMBINE.search(text):
        return "refuse"
    if _JOIN.search(text) and not _ALONGSIDE.search(text):
        return "refuse"
    if _ALONGSIDE.search(text) or (_TOTAL.search(text) and _VENDOR.search(text)):
        return "alongside"
    return None


def blocker_text(rows: list) -> str:
    """Explain why catalog edges were not executable. Rows are governed relationship objects."""

    if any(getattr(row, "validation_status", None) == "stale" for row in rows):
        return (
            "The relationship is stale because a dataset version changed. "
            "Revalidate it and approve it again before a query can use it."
        )
    if any(getattr(row, "approval_status", None) == "pending" for row in rows):
        return (
            "A relationship candidate exists, but it is not approved. "
            "Approval is required before this query can run. Pending relationships are not used."
        )
    if any(
        getattr(row, "approval_status", None) == "rejected" or getattr(row, "validation_status", None) == "rejected"
        for row in rows
    ):
        return "The relationship between these datasets was rejected and cannot be used."
    if any(getattr(row, "cardinality", None) == "many_to_many" or getattr(row, "fan_out_risk", None) == "unsafe" for row in rows):
        return "The only relationship between these datasets can multiply rows, so it cannot be executed."
    return "No approved relationship connects these datasets. Relay will not invent a join."


def interpret_business(
    session: Session | None,
    workspace_id: UUID,
    question: str,
    catalog: WorkspaceCatalog,
    *,
    started: float,
    timeout_ms: int,
) -> CrossOutcome | None:
    text = question.strip()
    # A clarification belongs to the previous question. A follow-up is classified
    # from its own clause so words in the original question cannot start a new plan.
    if "\nUser clarification:" in text:
        return None
    if "\nFollow-up:" in text:
        text = text.split("\nFollow-up:", 1)[1].strip()
    if not text:
        return None
    label = route_label(text)
    if label is None and combination_decision(text) is None and not (_PO.search(text) and _TOTAL.search(text)):
        return None
    if _VALUATION.search(text):
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=(
                "Accounting and settlement conversions are not available, and currencies are not "
                "triangulated across providers. This query was not executed."
            ),
        )
    named_codes = {
        token.upper()
        for token in re.findall(r"\b[A-Za-z]{3}\b", text)
        if token.upper() in {"USD", "EUR", "GBP", "QAR", "AED", "SAR", "INR"}
    }
    if _MIX_CURRENCY.search(text) or (_COMBINE.search(text) and (re.search(r"\bcurrenc", text, re.IGNORECASE) or len(named_codes) > 1)):
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=(
                "Amounts in different currencies are not added together. "
                "Ask for each currency separately, or name one reporting currency using the existing conversion rules."
            ),
        )
    if _CONTRACT.search(text) and _PO.search(text):
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed",
            message=(
                "Annual contract value is a vendor-level amount. Summing it once per purchase order would "
                "repeat the vendor amount. Relay will not apply DISTINCT to that amount."
            ),
        )
    named_key = _named_join_key(text)
    if named_key and _both_facts(text):
        return _named_key_refusal(text, catalog, named_key, started, timeout_ms)
    decision = combination_decision(text)
    if decision == "refuse":
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=(
                "Purchase-order totals and invoice totals are separate fact grains. "
                "Relay will not sum them from rows joined on a repeated business key. "
                "Ask for the two totals alongside each other and each amount will be aggregated on its own grain."
            ),
        )
    if decision == "alongside":
        return _alongside(session, workspace_id, text, catalog, started, timeout_ms)
    if _DROPPED_FILTER.search(text) and (_PO.search(text) or (_INVOICE.search(text) and _BY_PROJECT.search(text))):
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed",
            message=(
                "That filter is not part of this cross-dataset query, so no total was calculated. "
                "Ask for the unfiltered total, or name the filter on a single dataset."
            ),
        )
    if _PO.search(text) and _BY_PROJECT.search(text):
        return _dimension_query(
            session,
            workspace_id,
            text,
            catalog,
            started,
            timeout_ms,
            facts=_purchase_orders(catalog),
            dimensions=_project_registers(catalog),
            group="project",
            label_names=("project_name", "project"),
            key_names=("project_id",),
            metric="purchase_order_total",
            fact_label="purchase orders",
            force_count=not bool(_TOTAL.search(text)),
        )
    if _PO.search(text) and _BY_VENDOR.search(text):
        return _dimension_query(
            session,
            workspace_id,
            text,
            catalog,
            started,
            timeout_ms,
            facts=_purchase_orders(catalog),
            dimensions=_vendor_masters(catalog),
            group="vendor",
            label_names=("legal_name", "vendor_name"),
            key_names=("vendor_id",),
            metric="purchase_order_total",
            fact_label="purchase orders",
            local_label=("vendor_name", "vendor"),
        )
    if _PO.search(text) and _TOTAL.search(text):
        return _single_fact_total(text, catalog, started, timeout_ms, _purchase_orders(catalog), "purchase_order_total", "purchase orders")
    if _INVOICE.search(text) and _BY_PROJECT.search(text):
        return _dimension_query(
            session,
            workspace_id,
            text,
            catalog,
            started,
            timeout_ms,
            facts=_invoices(catalog),
            dimensions=_project_registers(catalog),
            group="project",
            label_names=("project_name", "project"),
            key_names=("project_id",),
            metric="invoice_total",
            fact_label="invoices",
            force_count=not bool(_TOTAL.search(text)),
        )
    if (
        _INVOICE.search(text)
        and _BY_VENDOR.search(text)
        and not _DROPPED_FILTER.search(text)
        and not re.search(r"\b(?:19|20)\d{2}\b", text)
        and _has_forward_path(catalog, _invoices(catalog), _vendor_masters(catalog))
    ):
        return _dimension_query(
            session,
            workspace_id,
            text,
            catalog,
            started,
            timeout_ms,
            facts=_invoices(catalog),
            dimensions=_vendor_masters(catalog),
            group="vendor",
            label_names=("legal_name", "vendor_name"),
            key_names=("vendor_id",),
            metric="invoice_total",
            fact_label="invoices",
        )
    if _HEADCOUNT.search(text) and _BY_DEPARTMENT.search(text):
        roster = _employee_rosters(catalog)
        masters = _department_masters(catalog)
        if not roster or not masters:
            return None
        if not _has_forward_path(catalog, roster, masters):
            return None
        return _dimension_query(
            session,
            workspace_id,
            text,
            catalog,
            started,
            timeout_ms,
            facts=roster,
            dimensions=masters,
            group="department",
            label_names=("department", "department_name"),
            key_names=("department", "department_name"),
            metric="employee_count",
            fact_label="employees",
            force_count=True,
        )
    if _PROJECT_COUNT.search(text) and _BY_DEPARTMENT.search(text):
        projects = _project_registers(catalog)
        masters = _department_masters(catalog)
        if not projects or not masters:
            return None
        if not _has_forward_path(catalog, projects, masters):
            return None
        return _dimension_query(
            session,
            workspace_id,
            text,
            catalog,
            started,
            timeout_ms,
            facts=projects,
            dimensions=masters,
            group="department",
            label_names=("department", "department_name"),
            key_names=("department", "department_name"),
            metric="project_count",
            fact_label="projects",
            force_count=True,
        )
    return None


def _dimension_query(
    session: Session | None,
    workspace_id: UUID,
    text: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
    *,
    facts: list[CatalogTable],
    dimensions: list[CatalogTable],
    group: str,
    label_names: tuple[str, ...],
    key_names: tuple[str, ...],
    metric: str,
    fact_label: str,
    local_label: tuple[str, ...] = (),
    force_count: bool = False,
) -> CrossOutcome:
    if not facts:
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=f"No {fact_label} dataset is available, so this total was not calculated.",
        )
    if len(facts) > 1:
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed",
            message=f"More than one {fact_label} dataset is available. Tell me which one to use.",
            options=tuple(table.dataset_name for table in facts[:8]),
        )
    fact = facts[0]
    counting = force_count or (_COUNT.search(text) and not _TOTAL.search(text))
    if not dimensions:
        if local_label and not counting:
            return _local_group(text, catalog, fact, local_label, metric, group)
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed",
            message=(
                f"No {group} dimension dataset is available. "
                "Relay will not invent a join from a similarly named column."
            ),
        )
    paths = find_paths(
        graph_from_catalog(catalog),
        {fact.id},
        {table.id for table in dimensions},
        max_edges=min(3, get_settings().relationship_max_edges),
    )
    if paths.status == "ambiguous":
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed",
            message=paths.message + " Relay did not pick a path.",
        )
    if paths.status != "found" or not paths.paths or not paths.paths[0]:
        if local_label and not counting and paths.status in {"none", "unsafe"}:
            return _local_group(text, catalog, fact, local_label, metric, group, paths)
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed",
            message=_missing_path_message(session, workspace_id, fact, dimensions, paths),
        )
    built = _plan_along_path(
        catalog,
        fact,
        paths.paths[0],
        label_names=label_names,
        key_names=key_names,
        counting=counting,
        metric=metric,
        group=group,
        limit=_limit(text),
    )
    if isinstance(built, str):
        direct = _missing_path_message(session, workspace_id, fact, dimensions, paths)
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed",
            message=direct + " " + built,
        )
    plan, memory = built
    return CrossOutcome(plan=plan, memory=memory, scope="cross_dataset", grounded=True)


def _plan_along_path(
    catalog: WorkspaceCatalog,
    fact: CatalogTable,
    path: tuple,
    *,
    label_names: tuple[str, ...],
    key_names: tuple[str, ...],
    counting: bool,
    metric: str,
    group: str,
    limit: int,
) -> tuple[StructuredQueryPlan, StructuredMemory] | str:
    joins: list[JoinSpec] = []
    node = fact.id
    used: list[CatalogRelationship] = []
    for edge in path:
        relationship = next((item for item in catalog.relationships if item.id == edge.id), None)
        if relationship is None:
            return "The relationship path is no longer in the approved catalog."
        if relationship.cardinality == "many_to_many" or not relationship.safe_for_aggregation:
            return (
                f"The relationship {relationship.left_column_name} to {relationship.right_column_name} "
                "is not safe to execute."
            )
        if edge.left_table_id != node:
            return (
                "The approved relationship does not run from this fact toward a unique dimension key. "
                "Relay will not reverse it, because that would multiply rows."
            )
        if relationship.left_column_name.lower() not in key_names and relationship.right_column_name.lower() not in key_names:
            if group != "department":
                return (
                    f"The approved key is {relationship.left_column_name}, not a different column with a similar name."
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
        used.append(relationship)
        node = edge.right_table_id
    dimension = catalog.table_by_id(node)
    if dimension is None:
        return "The dimension dataset in the approved path is not queryable."
    label = _named(dimension, label_names)
    if label is None:
        return f"The dimension dataset has no {group} name column, so the result was not grouped by a guessed column."
    key = _named(fact, key_names) or _named(fact, (used[0].left_column_name,))
    selections = [
        ColumnSelection(table_id=dimension.id, column_id=label.id, alias=group),
    ]
    if key is not None and key.id != label.id:
        selections.insert(0, ColumnSelection(table_id=fact.id, column_id=key.id, alias=f"{group}_id"))
    currency = _named(fact, ("currency", "currency_code"))
    if currency is not None and not counting:
        selections.append(ColumnSelection(table_id=fact.id, column_id=currency.id, alias="currency_code"))
    if counting:
        aggregations = [AggregationSpec(function="count", table_id=fact.id, alias="record_count")]
        sort_target = "record_count"
        measure_name = "row count"
    else:
        measure = _measure(fact)
        if measure is None:
            return f"{fact.dataset_name} has no amount column to total."
        aggregations = [
            AggregationSpec(function="sum", table_id=fact.id, column_id=measure.id, alias="total_amount")
        ]
        sort_target = "total_amount"
        measure_name = measure.source_name
    versions = ", ".join(
        f"{item.left_table_name} v{_version(catalog, item.left_table_id)}.{item.left_column_name}"
        f" -> {item.right_table_name} v{_version(catalog, item.right_table_id)}.{item.right_column_name}"
        f" ({item.cardinality}, {item.id})"
        for item in used
    )
    intent = (
        f"Aggregate {measure_name} on {fact.dataset_name} version {fact.version_number} "
        f"at the {fact.name} grain, grouped by {group}. "
        f"Approved path: {versions}. "
        "Currency stays on the source row and is not added across codes. "
        "The amount is not summed after a join that duplicates source rows."
    )
    plan = StructuredQueryPlan(
        interpreted_intent=intent[:500],
        source=TableRef(dataset_id=fact.dataset_id, table_id=fact.id),
        joins=joins,
        select=selections,
        aggregations=aggregations,
        group_by=list(selections),
        sort=[SortSpec(target=sort_target, direction="desc")],
        limit=limit,
    )
    memory = StructuredMemory(
        metric_id=metric,
        dataset_name=fact.dataset_name,
        source_table_id=str(fact.id),
        source_grain=f"{fact.name}.{measure_name}",
        relationship_ids=[item.id for item in used],
        join_summary=versions[:500],
        aggregation="count" if counting else "sum",
        group_by=[group],
        result_limit=limit,
    )
    return plan, memory


def _local_group(
    text: str,
    catalog: WorkspaceCatalog,
    fact: CatalogTable,
    names: tuple[str, ...],
    metric: str,
    group: str,
    paths: PathResult | None = None,
) -> CrossOutcome:
    column = _named(fact, names)
    if column is None:
        message = paths.message if paths is not None and paths.message else blocker_text([])
        return _direct(
            text,
            catalog,
            f"{message} The {group} name on {fact.dataset_name} is also unavailable, so no total was returned.",
        )
    currency = _named(fact, ("currency", "currency_code"))
    measure = _measure(fact)
    if measure is None:
        return _direct(text, catalog, f"{fact.dataset_name} has no amount column to total.")
    selections = [ColumnSelection(table_id=fact.id, column_id=column.id, alias=group)]
    if currency is not None:
        selections.append(ColumnSelection(table_id=fact.id, column_id=currency.id, alias="currency_code"))
    note = (
        f"Sum {measure.source_name} on {fact.dataset_name} version {fact.version_number} "
        f"by the {column.source_name} stored on that dataset. "
        "No approved dimension relationship was used, so the dimension master was not joined."
    )
    plan = StructuredQueryPlan(
        interpreted_intent=note[:500],
        source=TableRef(dataset_id=fact.dataset_id, table_id=fact.id),
        select=selections,
        aggregations=[AggregationSpec(function="sum", table_id=fact.id, column_id=measure.id, alias="total_amount")],
        group_by=list(selections),
        sort=[SortSpec(target="total_amount", direction="desc")],
        limit=_limit(text),
    )
    memory = StructuredMemory(
        metric_id=metric,
        dataset_name=fact.dataset_name,
        source_table_id=str(fact.id),
        source_grain=f"{fact.name}.{measure.source_name}",
        aggregation="sum",
        group_by=[group],
        result_limit=plan.limit,
    )
    return CrossOutcome(plan=plan, memory=memory, scope="single_dataset", grounded=True)


def _single_fact_total(
    text: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
    facts: list[CatalogTable],
    metric: str,
    fact_label: str,
) -> CrossOutcome:
    if len(facts) != 1:
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed" if len(facts) > 1 else "unsupported",
            message=(
                f"More than one {fact_label} dataset is available."
                if len(facts) > 1
                else f"No {fact_label} dataset is available."
            ),
        )
    fact = facts[0]
    measure = _measure(fact)
    if measure is None:
        return _outcome(text, catalog, started, timeout_ms, status="unsupported", message=f"{fact.dataset_name} has no amount column.")
    currency = _named(fact, ("currency", "currency_code"))
    selections = []
    if currency is not None:
        selections.append(ColumnSelection(table_id=fact.id, column_id=currency.id, alias="currency_code"))
    plan = StructuredQueryPlan(
        interpreted_intent=(
            f"Sum {measure.source_name} on {fact.dataset_name} version {fact.version_number}. "
            "No join was added. Currency is grouped and not combined."
        )[:500],
        source=TableRef(dataset_id=fact.dataset_id, table_id=fact.id),
        select=selections,
        aggregations=[AggregationSpec(function="sum", table_id=fact.id, column_id=measure.id, alias="total_amount")],
        group_by=list(selections),
        limit=_limit(text),
    )
    memory = StructuredMemory(
        metric_id=metric,
        dataset_name=fact.dataset_name,
        source_table_id=str(fact.id),
        source_grain=f"{fact.name}.{measure.source_name}",
        aggregation="sum",
    )
    return CrossOutcome(plan=plan, memory=memory, scope="single_dataset", grounded=True)


def _alongside(
    session: Session | None,
    workspace_id: UUID,
    text: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
) -> CrossOutcome:
    orders = _purchase_orders(catalog)
    invoices = _invoices(catalog)
    if len(orders) != 1 or len(invoices) != 1:
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message="Purchase-order and invoice datasets must both be present before their totals can be shown together.",
        )
    if session is None or not hasattr(session, "execute"):
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message="The two fact totals could not be executed.",
        )
    try:
        po_rows = _grouped_fact(session, workspace_id, catalog, orders[0])
        invoice_rows = _grouped_fact(session, workspace_id, catalog, invoices[0])
    except (PlanValidationError, QueryExecutionError) as exc:
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed" if getattr(exc, "clarification", False) else "unsupported",
            message=str(exc.message if hasattr(exc, "message") else exc),
        )
    names = _vendor_names(session, workspace_id, catalog)
    merged: dict[tuple[str, str], dict[str, str | None]] = {}
    for source_name, rows in (("purchase_order_total", po_rows), ("invoice_total", invoice_rows)):
        for row in rows:
            vendor_id = str(row.get("vendor_id") or "").strip()
            currency = str(row.get("currency_code") or "").strip()
            key = (vendor_id, currency)
            slot = merged.setdefault(
                key,
                {
                    "vendor_id": vendor_id or None,
                    "vendor": names.get(vendor_id),
                    "currency_code": currency or None,
                    "purchase_order_total": None,
                    "invoice_total": None,
                },
            )
            slot[source_name] = _plain_decimal(row.get("total_amount"))
    rows = [merged[key] for key in sorted(merged)]
    relationship_note = (
        "Vendor legal names use the approved vendor relationship."
        if names
        else "Vendor legal names were not joined because no approved vendor-master relationship is available."
    )
    answer = (
        "Purchase-order totals and invoice totals were aggregated separately on their own rows, "
        "then aligned by vendor id and currency. The fact tables were not joined, and the two amounts "
        "were not added into one expenditure. "
        + relationship_note
    )
    sources = [_source_ref(orders[0]), _source_ref(invoices[0])]
    response = _message(text, catalog, started, timeout_ms, status="answered", message=answer)
    return CrossOutcome(
        response=response.model_copy(
            update={
                "rows": rows,
                "row_count": len(rows),
                "datasets_used": sources,
                "grounded_answer": True,
                "query_scope": "cross_dataset",
                "interpreted_intent": answer[:500],
            }
        ),
        grounded=True,
    )


def _grouped_fact(session: Session, workspace_id: UUID, catalog: WorkspaceCatalog, table: CatalogTable) -> list[dict]:
    vendor = _named(table, ("vendor_id",))
    amount = _measure(table)
    currency = _named(table, ("currency", "currency_code"))
    if vendor is None or amount is None:
        raise PlanValidationError("missing_column", f"{table.dataset_name} has no vendor id and amount to pre-aggregate.")
    selections = [ColumnSelection(table_id=table.id, column_id=vendor.id, alias="vendor_id")]
    if currency is not None:
        selections.append(ColumnSelection(table_id=table.id, column_id=currency.id, alias="currency_code"))
    plan = StructuredQueryPlan(
        interpreted_intent=f"Pre-aggregate {amount.source_name} by vendor and currency on {table.name}.",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=selections,
        aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=amount.id, alias="total_amount")],
        group_by=list(selections),
        limit=MAX_LIMIT,
    )
    validated = validate_plan(plan, catalog)
    result = execute_validated_plan(session, workspace_id, validated)
    if result.truncated:
        raise PlanValidationError(
            "result_truncated",
            "The vendor groups did not fit in the result limit, so the comparison was not returned.",
            clarification=True,
        )
    return list(result.rows)


def _vendor_names(session: Session, workspace_id: UUID, catalog: WorkspaceCatalog) -> dict[str, str]:
    masters = _vendor_masters(catalog)
    facts = _purchase_orders(catalog) or _invoices(catalog)
    if not masters or not facts:
        return {}
    paths = find_paths(
        graph_from_catalog(catalog),
        {facts[0].id},
        {masters[0].id},
        max_edges=1,
    )
    if paths.status != "found" or not paths.paths or not paths.paths[0]:
        return {}
    master = masters[0]
    key = _named(master, ("vendor_id",))
    label = _named(master, ("legal_name", "vendor_name"))
    if key is None or label is None:
        return {}
    plan = StructuredQueryPlan(
        interpreted_intent="List vendor ids and legal names from the vendor master. No amounts are summed.",
        source=TableRef(dataset_id=master.dataset_id, table_id=master.id),
        select=[
            ColumnSelection(table_id=master.id, column_id=key.id, alias="vendor_id"),
            ColumnSelection(table_id=master.id, column_id=label.id, alias="vendor"),
        ],
        limit=MAX_LIMIT,
    )
    try:
        validated = validate_plan(plan, catalog)
        result = execute_validated_plan(session, workspace_id, validated)
    except (PlanValidationError, QueryExecutionError):
        return {}
    if result.truncated:
        return {}
    return {
        str(row.get("vendor_id") or "").strip(): str(row.get("vendor") or "").strip()
        for row in result.rows
        if str(row.get("vendor_id") or "").strip()
    }


def _named_key_refusal(
    text: str,
    catalog: WorkspaceCatalog,
    key: str,
    started: float,
    timeout_ms: int,
) -> CrossOutcome:
    approved = {
        rel.left_column_name.lower()
        for rel in catalog.relationships
    } | {rel.right_column_name.lower() for rel in catalog.relationships}
    if key.lower() not in approved:
        return _outcome(
            text,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed",
            message=(
                f"The requested join key '{key}' is not an approved relationship. "
                "Relay will not substitute a different key."
            ),
        )
    return _outcome(
        text,
        catalog,
        started,
        timeout_ms,
        status="unsupported",
        message=(
            f"Even where '{key}' is approved, purchase orders and invoices are not summed from one joined row set. "
            "Ask for the totals alongside each other."
        ),
    )


def _missing_path_message(
    session: Session | None,
    workspace_id: UUID,
    fact: CatalogTable,
    dimensions: list[CatalogTable],
    paths: PathResult,
) -> str:
    rows = []
    target_ids = {table.id for table in dimensions}
    if session is not None and hasattr(session, "execute"):
        try:
            rows = [
                row
                for row in list_relationships(session, workspace_id)
                if row.source_table_id == fact.id and row.target_table_id in target_ids
            ]
        except Exception:
            rows = []
    base = blocker_text(rows)
    if paths.status == "unsafe":
        base = paths.message
    return base


def _has_forward_path(catalog: WorkspaceCatalog, facts: list[CatalogTable], dimensions: list[CatalogTable]) -> bool:
    if len(facts) != 1:
        return False
    paths = find_paths(
        graph_from_catalog(catalog),
        {facts[0].id},
        {table.id for table in dimensions},
        max_edges=min(3, get_settings().relationship_max_edges),
    )
    return paths.status == "found" and bool(paths.paths and paths.paths[0])


def _both_facts(text: str) -> bool:
    return bool(_PO.search(text) and _INVOICE.search(text))


def _named_join_key(text: str) -> str | None:
    if not _JOIN.search(text):
        return None
    match = _JOIN_ON.search(text)
    if match is None:
        return None
    return match.group(1)


def _limit(text: str) -> int:
    match = _TOP.search(text)
    if match is None:
        return MAX_LIMIT
    token = match.group(1).lower()
    if token.isdigit():
        return max(1, min(int(token), MAX_LIMIT))
    return _TOP_WORDS.get(token, MAX_LIMIT)


def _measure(table: CatalogTable) -> CatalogColumn | None:
    for name in ("total_amount", "amount"):
        column = _named(table, (name,))
        if column is not None and column.is_numeric:
            return column
    return None


def _named(table: CatalogTable, names: tuple[str, ...]) -> CatalogColumn | None:
    wanted = {name.lower() for name in names}
    for column in table.columns:
        if column.source_name.lower() in wanted:
            return column
    return None


def _version(catalog: WorkspaceCatalog, table_id: UUID) -> int:
    table = catalog.table_by_id(table_id)
    return table.version_number if table is not None else 0


def _names(table: CatalogTable) -> set[str]:
    return {column.source_name.lower() for column in table.columns}


def _purchase_orders(catalog: WorkspaceCatalog) -> list[CatalogTable]:
    found = []
    for table in catalog.tables:
        names = _names(table)
        if "po_number" in names and "vendor_id" in names and "balance_due" not in names and ({"total_amount", "amount"} & names):
            found.append(table)
    return found


def _invoices(catalog: WorkspaceCatalog) -> list[CatalogTable]:
    found = []
    for table in catalog.tables:
        names = _names(table)
        if "balance_due" in names and "vendor_id" in names and "po_number" in names:
            found.append(table)
    return found


def _vendor_masters(catalog: WorkspaceCatalog) -> list[CatalogTable]:
    return [table for table in catalog.tables if "vendor_id" in _names(table) and "legal_name" in _names(table)]


def _project_registers(catalog: WorkspaceCatalog) -> list[CatalogTable]:
    return [
        table
        for table in catalog.tables
        if "project_id" in _names(table) and "project_name" in _names(table) and "po_number" not in _names(table)
    ]


def _department_masters(catalog: WorkspaceCatalog) -> list[CatalogTable]:
    found = []
    for table in catalog.tables:
        names = _names(table)
        if "department_id" in names and "department" in names and "employee_id" not in names and "project_id" not in names:
            found.append(table)
    return found


def _employee_rosters(catalog: WorkspaceCatalog) -> list[CatalogTable]:
    found = []
    for table in catalog.tables:
        names = _names(table)
        if "department" in names and ({"first_name", "employee_name"} & names) and "employee_id" in names:
            found.append(table)
    return found


def _source_ref(table: CatalogTable) -> DatasetSourceRefView:
    return DatasetSourceRefView(
        dataset_id=table.dataset_id,
        dataset_name=table.dataset_name,
        version_id=table.version_id,
        version_number=table.version_number,
        table_id=table.id,
        table_name=table.name,
        filename=table.filename,
    )


def _plain_decimal(value: object) -> str | None:
    if value is None or value == "":
        return None
    try:
        rendered = Decimal(str(value))
    except Exception:
        return None
    text = format(rendered, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _direct(text: str, catalog: WorkspaceCatalog, message: str) -> CrossOutcome:
    return _outcome(text, catalog, 0.0, 30000, status="clarification_needed", message=message)


def _outcome(
    text: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
    *,
    status: str,
    message: str,
    options: tuple[str, ...] = (),
) -> CrossOutcome:
    response = _message(text, catalog, started, timeout_ms, status=status, message=message, options=options)
    return CrossOutcome(
        response=response.model_copy(update={"grounded_answer": True, "query_scope": "cross_dataset"}),
        grounded=True,
    )
