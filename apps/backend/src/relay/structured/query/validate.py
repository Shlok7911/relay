"""Deterministic validation of a StructuredQueryPlan against a WorkspaceCatalog.

Validation runs before any SQL is compiled or executed. It resolves stable UUIDs
to catalog objects, blocks unverified or fan-out-prone joins, enforces operator
and aggregation type rules, and detects date ambiguity and financial currency
requirements up front.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
from uuid import UUID

from relay.structured.query.catalog import (
    CatalogColumn,
    CatalogRelationship,
    CatalogTable,
    WorkspaceCatalog,
)
from relay.structured.query.plan import (
    MAX_DATASETS,
    MAX_FILTERS,
    MAX_JOIN_OUTPUT_ROWS,
    AggregationSpec,
    ColumnSelection,
    DateRangeFilter,
    FilterCondition,
    JoinSpec,
    StructuredQueryPlan,
)
from relay.structured.validate import CURRENCY_CODES

_SAFE_KEY = re.compile(r"[^a-zA-Z0-9_]+")
_AMBIGUOUS_CURRENCY_SYMBOLS = frozenset({"$"})


class PlanValidationError(Exception):
    """Raised when a query plan violates schema, safety, or correctness rules."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        clarification: bool = False,
        options: tuple[str, ...] = (),
    ) -> None:
        self.code = code
        self.message = message
        self.clarification = clarification
        self.options = options
        super().__init__(message)


@dataclass(frozen=True)
class ResolvedJoin:
    spec: JoinSpec
    relationship: CatalogRelationship
    left_table: CatalogTable
    left_column: CatalogColumn
    right_table: CatalogTable
    right_column: CatalogColumn


@dataclass(frozen=True)
class ResolvedSelection:
    spec: ColumnSelection
    table: CatalogTable
    column: CatalogColumn
    output_key: str
    display_label: str


@dataclass(frozen=True)
class ResolvedAggregation:
    spec: AggregationSpec
    table: CatalogTable
    column: CatalogColumn | None
    output_key: str
    display_label: str
    is_financial: bool
    currency_column: CatalogColumn | None


@dataclass(frozen=True)
class MonetaryCheckContext:
    table: CatalogTable
    amount_column: CatalogColumn
    currency_column: CatalogColumn | None
    currency_filtered_to: str | None
    currency_grouped: bool


@dataclass(frozen=True)
class ValidatedPlan:
    plan: StructuredQueryPlan
    source_table: CatalogTable
    active_tables: dict[UUID, CatalogTable]
    joins: tuple[ResolvedJoin, ...]
    selections: tuple[ResolvedSelection, ...]
    group_by: tuple[ResolvedSelection, ...]
    aggregations: tuple[ResolvedAggregation, ...]
    referenced_columns: tuple[tuple[CatalogTable, CatalogColumn], ...]
    temporal_columns_used: tuple[tuple[CatalogTable, CatalogColumn], ...]
    monetary_checks: tuple[MonetaryCheckContext, ...]
    applied_filters: tuple[str, ...]
    warnings: tuple[str, ...]


def validate_plan(plan: StructuredQueryPlan, catalog: WorkspaceCatalog) -> ValidatedPlan:
    source_table = _resolve_table(catalog, plan.source.dataset_id, plan.source.table_id)
    active_tables: dict[UUID, CatalogTable] = {source_table.id: source_table}
    resolved_joins: list[ResolvedJoin] = []

    has_financial_agg = False
    # Check joins first so active_tables is complete before inspecting columns.
    for join_spec in plan.joins:
        if join_spec.left_table_id not in active_tables:
            raise PlanValidationError(
                "invalid_join_order",
                "Each join must connect to the source table or a previously joined table.",
            )
        if join_spec.right_table_id in active_tables:
            raise PlanValidationError(
                "duplicate_join_table",
                "The same sheet cannot be joined more than once in one query.",
            )
        left_table = active_tables[join_spec.left_table_id]
        right_table = _resolve_table(catalog, join_spec.right_dataset_id, join_spec.right_table_id)
        left_col = _resolve_column(left_table, join_spec.left_column_id)
        right_col = _resolve_column(right_table, join_spec.right_column_id)
        relationship = _verify_join_relationship(catalog, left_table, left_col, right_table, right_col)
        active_tables[right_table.id] = right_table
        resolved_joins.append(
            ResolvedJoin(
                spec=join_spec,
                relationship=relationship,
                left_table=left_table,
                left_column=left_col,
                right_table=right_table,
                right_column=right_col,
            )
        )

    referenced: dict[tuple[UUID, UUID], tuple[CatalogTable, CatalogColumn]] = {}
    temporal_used: dict[tuple[UUID, UUID], tuple[CatalogTable, CatalogColumn]] = {}
    warnings: list[str] = []

    def track(table: CatalogTable, column: CatalogColumn, *, temporal_op: bool = False) -> None:
        referenced[(table.id, column.id)] = (table, column)
        if temporal_op and column.is_temporal:
            temporal_used[(table.id, column.id)] = (table, column)

    for join in resolved_joins:
        track(join.left_table, join.left_column)
        track(join.right_table, join.right_column)

    # Validate filters and date ranges.
    all_conditions = plan.filters.all_conditions() if plan.filters is not None else []
    if len(all_conditions) + len(plan.date_ranges) > MAX_FILTERS:
        raise PlanValidationError(
            "too_many_filters",
            f"Query plans may include at most {MAX_FILTERS} filter conditions.",
        )

    applied_filters: list[str] = []
    for condition in all_conditions:
        table = _active_table(active_tables, condition.table_id)
        column = _resolve_column(table, condition.column_id)
        _validate_filter_condition(condition, column)
        track(table, column, temporal_op=column.is_temporal)
        applied_filters.append(_describe_condition(table, column, condition))

    for date_range in plan.date_ranges:
        table = _active_table(active_tables, date_range.table_id)
        column = _resolve_column(table, date_range.column_id)
        if not column.is_temporal:
            raise PlanValidationError(
                "invalid_date_range_column",
                f"Column '{column.source_name}' in '{table.name}' is not a date column.",
            )
        track(table, column, temporal_op=True)
        applied_filters.append(_describe_date_range(table, column, date_range))

    # Validate group_by and select projections.
    used_keys: set[str] = set()
    resolved_group_by: list[ResolvedSelection] = []
    group_by_signature: dict[tuple[UUID, UUID, str | None], ResolvedSelection] = {}
    for spec in plan.group_by:
        table = _active_table(active_tables, spec.table_id)
        column = _resolve_column(table, spec.column_id)
        if spec.time_grain is not None and not column.is_temporal:
            raise PlanValidationError(
                "invalid_time_grain",
                f"Time grouping '{spec.time_grain}' can only be applied to a date column, not '{column.source_name}'.",
            )
        track(table, column, temporal_op=spec.time_grain is not None or column.is_temporal)
        sig = (table.id, column.id, spec.time_grain)
        if sig in group_by_signature:
            raise PlanValidationError(
                "duplicate_group_by",
                f"Column '{column.source_name}' is listed more than once in group_by.",
            )
        output_key = _output_key(spec, column, used_keys)
        resolved = ResolvedSelection(
            spec=spec,
            table=table,
            column=column,
            output_key=output_key,
            display_label=_selection_label(column, spec.time_grain),
        )
        resolved_group_by.append(resolved)
        group_by_signature[sig] = resolved

    resolved_selections: list[ResolvedSelection] = []
    selection_by_sig: dict[tuple[UUID, UUID, str | None], ResolvedSelection] = {}
    for spec in plan.select:
        table = _active_table(active_tables, spec.table_id)
        column = _resolve_column(table, spec.column_id)
        if spec.time_grain is not None and not column.is_temporal:
            raise PlanValidationError(
                "invalid_time_grain",
                f"Time grouping '{spec.time_grain}' can only be applied to a date column, not '{column.source_name}'.",
            )
        track(table, column, temporal_op=spec.time_grain is not None)
        sig = (table.id, column.id, spec.time_grain)
        if plan.aggregations and sig not in group_by_signature:
            raise PlanValidationError(
                "unaggregated_select_column",
                f"Selected column '{column.source_name}' must appear in group_by when aggregations are used.",
            )
        if sig in group_by_signature:
            resolved = group_by_signature[sig]
            if spec.alias is not None and spec.alias != resolved.output_key:
                if spec.alias in used_keys:
                    raise PlanValidationError(
                        "duplicate_alias",
                        f"Output alias '{spec.alias}' is used more than once.",
                    )
                used_keys.add(spec.alias)
                resolved = ResolvedSelection(
                    spec=spec,
                    table=table,
                    column=column,
                    output_key=spec.alias,
                    display_label=_selection_label(column, spec.time_grain),
                )
                group_by_signature[sig] = resolved
                resolved_group_by = [
                    resolved if (item.table.id, item.column.id, item.spec.time_grain) == sig else item
                    for item in resolved_group_by
                ]
        else:
            output_key = _output_key(spec, column, used_keys)
            resolved = ResolvedSelection(
                spec=spec,
                table=table,
                column=column,
                output_key=output_key,
                display_label=_selection_label(column, spec.time_grain),
            )
        resolved_selections.append(resolved)
        selection_by_sig[sig] = resolved

    # Ensure every group_by column is projected so aggregated results stay explainable.
    for grouped in resolved_group_by:
        sig = (grouped.table.id, grouped.column.id, grouped.spec.time_grain)
        if sig not in selection_by_sig:
            resolved_selections.append(grouped)
            selection_by_sig[sig] = grouped

    # Validate aggregations.
    resolved_aggs: list[ResolvedAggregation] = []
    for agg in plan.aggregations:
        table = _active_table(active_tables, agg.table_id)
        if agg.alias in used_keys:
            raise PlanValidationError(
                "duplicate_alias",
                f"Output alias '{agg.alias}' is used more than once.",
            )
        used_keys.add(agg.alias)
        column: CatalogColumn | None = None
        if agg.column_id is not None:
            column = _resolve_column(table, agg.column_id)
            _validate_aggregation_column(agg, column)
            track(table, column, temporal_op=column.is_temporal and agg.function in {"min", "max"})
        is_financial = _is_financial_aggregation(agg, table, column)
        if is_financial:
            has_financial_agg = True
        currency_col = _single_currency_column(table)
        if is_financial and currency_col is not None:
            track(table, currency_col)
        resolved_aggs.append(
            ResolvedAggregation(
                spec=agg,
                table=table,
                column=column,
                output_key=agg.alias,
                display_label=_aggregation_label(agg, column),
                is_financial=is_financial,
                currency_column=currency_col,
            )
        )

    # Extra guard: if financial aggregations are combined with joins, every join
    # must be certified safe_for_aggregation (unique right key, no fan-out).
    if has_financial_agg:
        for join in resolved_joins:
            if not join.relationship.safe_for_aggregation:
                raise PlanValidationError(
                    "unsafe_financial_join",
                    f"Joining '{join.left_table.name}' to '{join.right_table.name}' could inflate financial aggregations.",
                    clarification=True,
                )
    _guard_metric_grain(resolved_joins, resolved_aggs)
    _guard_query_complexity(source_table, resolved_joins)
    for join in resolved_joins:
        if join.relationship.explanation:
            warnings.append(join.relationship.explanation)

    # Validate sort targets.
    valid_sort_targets: set[str] = {item.output_key for item in resolved_selections}
    valid_sort_targets.update(item.output_key for item in resolved_aggs)
    if not resolved_aggs:
        for item in resolved_selections:
            valid_sort_targets.add(str(item.column.id))
    for sort_spec in plan.sort:
        if sort_spec.target not in valid_sort_targets:
            raise PlanValidationError(
                "invalid_sort_target",
                f"Sort target '{sort_spec.target}' does not match any selected column or aggregation alias.",
            )
        # If sorting on a temporal column, record it for ambiguity checks.
        for item in resolved_selections:
            if sort_spec.target in {item.output_key, str(item.column.id)} and item.column.is_temporal:
                temporal_used[(item.table.id, item.column.id)] = (item.table, item.column)

    # Check static ambiguous-date flags on any temporal column that affects the answer.
    if plan.date_order is None:
        for table, column in temporal_used.values():
            if column.has_ambiguous_dates:
                raise PlanValidationError(
                    "ambiguous_date_format",
                    (
                        f"Column '{column.source_name}' in '{table.name}' contains ambiguous slash dates "
                        "(e.g. 01/02/2026 could mean Jan 2 in MM/DD/YYYY or Feb 1 in DD/MM/YYYY). "
                        "Please specify whether dates are month-first (MM/DD/YYYY) or day-first (DD/MM/YYYY)."
                    ),
                    clarification=True,
                    options=("Use month-first (MM/DD/YYYY)", "Use day-first (DD/MM/YYYY)"),
                )

    # Prepare financial currency verification contexts for execution.
    monetary_checks = _build_monetary_checks(
        plan=plan,
        resolved_aggs=resolved_aggs,
        resolved_group_by=resolved_group_by,
        active_tables=active_tables,
    )

    # Surface static data-quality warnings on touched tables/columns.
    for table, column in referenced.values():
        if column.has_formulas:
            warnings.append(
                f"Column '{column.source_name}' in '{table.name}' contains formula text that will not be evaluated as calculated numbers."
            )
    for table in active_tables.values():
        if table.has_formulas and not any(col.has_formulas for t, col in referenced.values() if t.id == table.id):
            warnings.append(
                f"Sheet '{table.name}' contains un-evaluated formula cells stored as text."
            )

    return ValidatedPlan(
        plan=plan,
        source_table=source_table,
        active_tables=active_tables,
        joins=tuple(resolved_joins),
        selections=tuple(resolved_selections),
        group_by=tuple(resolved_group_by),
        aggregations=tuple(resolved_aggs),
        referenced_columns=tuple(referenced.values()),
        temporal_columns_used=tuple(temporal_used.values()),
        monetary_checks=monetary_checks,
        applied_filters=tuple(applied_filters),
        warnings=tuple(dict.fromkeys(warnings)),
    )


def _guard_metric_grain(joins: list[ResolvedJoin], aggregations: list[ResolvedAggregation]) -> None:
    """Stop parent-level amounts and entity counts from being repeated by child rows.

    A unique right-hand key keeps the left table from duplicating. It does not
    make it safe to sum the right-hand table's amount once per left-hand row.
    DISTINCT is not applied to financial amounts.
    """

    for join in joins:
        if join.relationship.cardinality == "many_to_many":
            raise PlanValidationError(
                "unsafe_many_to_many",
                (
                    f"The relationship between '{join.left_table.name}' and '{join.right_table.name}' "
                    "is many-to-many and cannot be executed."
                ),
                clarification=True,
            )
        if join.relationship.cardinality == "many_to_one":
            parent_id = join.right_table.id
            parent_name = join.right_table.name
            child_name = join.left_table.name
        elif join.relationship.cardinality == "one_to_many":
            parent_id = join.left_table.id
            parent_name = join.left_table.name
            child_name = join.right_table.name
        else:
            continue
        for agg in aggregations:
            if agg.table.id != parent_id:
                continue
            if agg.is_financial and agg.spec.function in {"sum", "avg"}:
                raise PlanValidationError(
                    "financial_grain_fanout",
                    (
                        f"Summing {parent_name}.{agg.column.source_name if agg.column else 'amount'} "
                        f"after joining {child_name} would repeat parent amounts once per child row. "
                        "Relay will not hide that by applying DISTINCT to financial amounts."
                    ),
                    clarification=True,
                )
            if agg.spec.function == "count" and not agg.spec.distinct:
                raise PlanValidationError(
                    "entity_count_fanout",
                    (
                        f"Counting rows in {parent_name} after joining {child_name} would multiply the count. "
                        "Count the child grain, or count distinct parent keys."
                    ),
                    clarification=True,
                )


def _guard_query_complexity(source: CatalogTable, joins: list[ResolvedJoin]) -> None:
    dataset_ids = {source.dataset_id, *(join.right_table.dataset_id for join in joins)}
    dataset_ids.update(join.left_table.dataset_id for join in joins)
    if len(dataset_ids) > MAX_DATASETS:
        raise PlanValidationError(
            "too_many_datasets",
            f"A query can use at most {MAX_DATASETS} datasets.",
        )
    estimate = max(source.row_count, 0)
    for join in joins:
        if join.relationship.cardinality in {"one_to_many", "many_to_many"}:
            distinct = max(join.right_column.distinct_count, 1)
            expansion = max(1, join.right_table.row_count / distinct)
            estimate = int(estimate * expansion)
    if estimate > MAX_JOIN_OUTPUT_ROWS:
        raise PlanValidationError(
            "join_output_too_large",
            "The estimated join output exceeds the row limit, so the query was not executed.",
        )


def _resolve_table(catalog: WorkspaceCatalog, dataset_id: UUID, table_id: UUID) -> CatalogTable:
    table = catalog.table_by_id(table_id)
    if table is not None and table.dataset_id == dataset_id:
        return table
    status_entry = catalog.dataset_status_by_id(dataset_id)
    if status_entry is not None and status_entry.availability != "queryable":
        raise PlanValidationError(
            f"dataset_{status_entry.availability}",
            status_entry.reason,
        )
    raise PlanValidationError(
        "table_not_found",
        "The requested dataset or sheet is not available in the workspace's queryable current versions.",
    )


def _active_table(active_tables: dict[UUID, CatalogTable], table_id: UUID) -> CatalogTable:
    table = active_tables.get(table_id)
    if table is None:
        raise PlanValidationError(
            "table_not_in_query",
            "Column reference points to a sheet that is not included in the query source or joins.",
        )
    return table


def _resolve_column(table: CatalogTable, column_id: UUID) -> CatalogColumn:
    column = table.column_by_id(column_id)
    if column is None:
        raise PlanValidationError(
            "column_not_found",
            f"Column does not exist on sheet '{table.name}'.",
        )
    return column


def _verify_join_relationship(
    catalog: WorkspaceCatalog,
    left_table: CatalogTable,
    left_col: CatalogColumn,
    right_table: CatalogTable,
    right_col: CatalogColumn,
) -> CatalogRelationship:
    relationship = catalog.find_relationship(left_table.id, left_col.id, right_table.id, right_col.id)
    if relationship is not None:
        return relationship
    if left_col.semantic_role is not None and left_col.semantic_role == right_col.semantic_role:
        if right_col.duplicate_count > 0:
            raise PlanValidationError(
                "unsafe_join_fanout",
                (
                    f"Cannot join '{left_table.name}' to '{right_table.name}' on '{right_col.source_name}' "
                    f"because '{right_table.name}.{right_col.source_name}' has {right_col.duplicate_count} duplicate key(s), "
                    "which could cause row fan-out and inflate results."
                ),
                clarification=True,
            )
        if right_col.null_count > 0:
            raise PlanValidationError(
                "unsafe_join_null_keys",
                (
                    f"Cannot safely join to '{right_table.name}' on '{right_col.source_name}' "
                    f"because the dimension key contains {right_col.null_count} missing value(s)."
                ),
                clarification=True,
            )
    raise PlanValidationError(
        "unverified_join",
        (
            f"No reliable relationship is established between '{left_table.name}.{left_col.source_name}' "
            f"and '{right_table.name}.{right_col.source_name}'."
        ),
        clarification=True,
    )


def _validate_filter_condition(condition: FilterCondition, column: CatalogColumn) -> None:
    op = condition.operator
    if op in {"is_null", "is_not_null"}:
        return
    if op in {"contains", "starts_with"}:
        if not isinstance(condition.value, str) or not condition.value.strip():
            raise PlanValidationError(
                "invalid_filter_value",
                f"Operator '{op}' requires a non-empty text value for '{column.source_name}'.",
            )
        if column.is_numeric or column.is_temporal or column.is_boolean:
            raise PlanValidationError(
                "incompatible_operator",
                f"Text operator '{op}' cannot be used on '{column.source_name}' ({column.inferred_type}).",
            )
        return
    if op in {"gt", "gte", "lt", "lte"}:
        if not (column.is_numeric or column.is_temporal):
            raise PlanValidationError(
                "incompatible_operator",
                f"Comparison operator '{op}' requires a numeric or date column, not '{column.source_name}' ({column.inferred_type}).",
            )
    if column.is_currency:
        values = condition.values if op == "in" else [condition.value]
        for raw in values or []:
            text = str(raw).strip()
            if text in _AMBIGUOUS_CURRENCY_SYMBOLS:
                raise PlanValidationError(
                    "ambiguous_currency_filter",
                    f"Currency symbol '{text}' is ambiguous (e.g. USD, CAD, AUD, SGD). Specify a 3-letter ISO currency code.",
                    clarification=True,
                    options=("USD", "CAD", "AUD", "QAR", "EUR", "GBP"),
                )
            if text.upper() not in CURRENCY_CODES:
                raise PlanValidationError(
                    "invalid_currency_filter",
                    f"Currency filter value '{text}' is not a recognised ISO currency code.",
                    clarification=True,
                )
        return
    if column.is_numeric:
        values = condition.values if op == "in" else [condition.value]
        for raw in values or []:
            _require_decimal(raw, column.source_name)
        return
    if column.is_temporal:
        values = condition.values if op == "in" else [condition.value]
        for raw in values or []:
            _require_iso_date(raw, column.source_name)
        return
    if column.is_boolean:
        if op not in {"eq", "neq", "in"}:
            raise PlanValidationError(
                "incompatible_operator",
                f"Operator '{op}' is not supported for boolean column '{column.source_name}'.",
            )
        values = condition.values if op == "in" else [condition.value]
        for raw in values or []:
            _require_boolean(raw, column.source_name)


def _validate_aggregation_column(agg: AggregationSpec, column: CatalogColumn) -> None:
    if agg.function in {"sum", "avg"} and not column.is_numeric:
        raise PlanValidationError(
            "incompatible_aggregation",
            f"Aggregation '{agg.function.upper()}' requires a numeric column, not '{column.source_name}' ({column.inferred_type}).",
        )
    if agg.function in {"min", "max"} and not (column.is_numeric or column.is_temporal):
        raise PlanValidationError(
            "incompatible_aggregation",
            f"Aggregation '{agg.function.upper()}' requires a numeric or date column, not '{column.source_name}' ({column.inferred_type}).",
        )


def _is_financial_aggregation(
    agg: AggregationSpec,
    table: CatalogTable,
    column: CatalogColumn | None,
) -> bool:
    if column is None or agg.function == "count":
        return False
    if column.is_monetary:
        return True
    # Any numeric aggregation on a sheet that carries a currency column is treated
    # as currency-sensitive unless the column is clearly an integer count/quantity.
    if column.inferred_type == "decimal" and bool(table.currency_columns()):
        return True
    return False


def _single_currency_column(table: CatalogTable) -> CatalogColumn | None:
    cols = table.currency_columns()
    if len(cols) == 1:
        return cols[0]
    if len(cols) > 1:
        raise PlanValidationError(
            "multiple_currency_columns",
            f"Sheet '{table.name}' has multiple currency columns; clarify which currency column applies.",
            clarification=True,
            options=tuple(col.source_name for col in cols),
        )
    return None


def _build_monetary_checks(
    *,
    plan: StructuredQueryPlan,
    resolved_aggs: list[ResolvedAggregation],
    resolved_group_by: list[ResolvedSelection],
    active_tables: dict[UUID, CatalogTable],
) -> tuple[MonetaryCheckContext, ...]:
    grouped_cols = {(item.table.id, item.column.id) for item in resolved_group_by}
    checks: list[MonetaryCheckContext] = []
    seen: set[tuple[UUID, UUID]] = set()
    for agg in resolved_aggs:
        if not agg.is_financial or agg.column is None:
            continue
        key = (agg.table.id, agg.column.id)
        if key in seen:
            continue
        seen.add(key)
        currency_col = agg.currency_column
        currency_filtered_to = _single_currency_filter(plan, agg.table.id, currency_col)
        currency_grouped = currency_col is not None and (agg.table.id, currency_col.id) in grouped_cols
        checks.append(
            MonetaryCheckContext(
                table=agg.table,
                amount_column=agg.column,
                currency_column=currency_col,
                currency_filtered_to=currency_filtered_to,
                currency_grouped=currency_grouped,
            )
        )
    return tuple(checks)


def _single_currency_filter(
    plan: StructuredQueryPlan,
    table_id: UUID,
    currency_col: CatalogColumn | None,
) -> str | None:
    """Return the ISO currency code when top-level AND filters pin currency to one value."""

    if currency_col is None or plan.filters is None:
        return None
    if plan.filters.logic != "and":
        return None
    pinned: set[str] = set()
    for condition in plan.filters.conditions:
        if condition.table_id != table_id or condition.column_id != currency_col.id:
            continue
        if condition.operator == "eq" and condition.value is not None:
            pinned.add(str(condition.value).strip().upper())
        elif condition.operator == "in" and condition.values and len(condition.values) == 1:
            pinned.add(str(condition.values[0]).strip().upper())
    if len(pinned) == 1:
        return next(iter(pinned))
    return None


def _require_decimal(value: object, column_name: str) -> Decimal:
    if isinstance(value, bool):
        raise PlanValidationError(
            "invalid_numeric_filter",
            f"Numeric column '{column_name}' cannot be compared to a boolean value.",
        )
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise PlanValidationError(
            "invalid_numeric_filter",
            f"Filter value '{value}' is not a valid number for column '{column_name}'.",
        ) from exc
    if not parsed.is_finite():
        raise PlanValidationError(
            "invalid_numeric_filter",
            f"Filter value '{value}' must be a finite number for column '{column_name}'.",
        )
    return parsed


def _require_iso_date(value: object, column_name: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise PlanValidationError(
            "invalid_date_filter",
            f"Date column '{column_name}' requires an ISO date string (YYYY-MM-DD).",
        )
    text = value.strip()
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise PlanValidationError(
            "invalid_date_filter",
            f"Filter value '{value}' is not a valid ISO date (YYYY-MM-DD) for column '{column_name}'.",
        ) from exc


def _require_boolean(value: object, column_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false", "yes", "no"}:
        return value.strip().lower() in {"true", "yes"}
    raise PlanValidationError(
        "invalid_boolean_filter",
        f"Filter value '{value}' is not a valid boolean for column '{column_name}'.",
    )


def _output_key(spec: ColumnSelection, column: CatalogColumn, used_keys: set[str]) -> str:
    if spec.alias is not None:
        if spec.alias in used_keys:
            raise PlanValidationError(
                "duplicate_alias",
                f"Output alias '{spec.alias}' is used more than once.",
            )
        used_keys.add(spec.alias)
        return spec.alias
    base = _SAFE_KEY.sub("_", column.source_name.strip().lower()).strip("_") or f"col_{column.ordinal + 1}"
    if base[0].isdigit():
        base = f"c_{base}"
    if spec.time_grain is not None:
        base = f"{base}_{spec.time_grain}"
    candidate = base[:60]
    counter = 2
    while candidate in used_keys:
        candidate = f"{base[:55]}_{counter}"
        counter += 1
    used_keys.add(candidate)
    return candidate


def _selection_label(column: CatalogColumn, time_grain: str | None) -> str:
    if time_grain is not None:
        return f"{column.source_name} ({time_grain})"
    return column.source_name


def _aggregation_label(agg: AggregationSpec, column: CatalogColumn | None) -> str:
    fn = agg.function.upper()
    if column is None:
        return "COUNT(*)"
    if agg.distinct:
        return f"COUNT(DISTINCT {column.source_name})"
    return f"{fn}({column.source_name})"


def _describe_condition(table: CatalogTable, column: CatalogColumn, condition: FilterCondition) -> str:
    target = f"{table.name}.{column.source_name}"
    op_map = {
        "eq": "=",
        "neq": "!=",
        "gt": ">",
        "gte": ">=",
        "lt": "<",
        "lte": "<=",
        "contains": "contains",
        "starts_with": "starts with",
        "is_null": "is empty",
        "is_not_null": "is not empty",
        "in": "in",
    }
    if condition.operator in {"is_null", "is_not_null"}:
        return f"{target} {op_map[condition.operator]}"
    if condition.operator == "in":
        rendered = ", ".join(str(item) for item in (condition.values or []))
        return f"{target} in [{rendered}]"
    return f"{target} {op_map[condition.operator]} {condition.value}"


def _describe_date_range(table: CatalogTable, column: CatalogColumn, date_range: DateRangeFilter) -> str:
    target = f"{table.name}.{column.source_name}"
    if date_range.start is not None and date_range.end is not None:
        bound = "inclusive" if date_range.inclusive else "exclusive"
        return f"{target} between {date_range.start.isoformat()} and {date_range.end.isoformat()} ({bound})"
    if date_range.start is not None:
        op = ">=" if date_range.inclusive else ">"
        return f"{target} {op} {date_range.start.isoformat()}"
    op = "<=" if date_range.inclusive else "<"
    return f"{target} {op} {date_range.end.isoformat()}"
