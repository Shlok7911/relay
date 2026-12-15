"""Compile a ValidatedPlan into strictly parameterized SQLAlchemy Core SELECT statements.

Only ``structured_records`` rows scoped to ``workspace_id`` and validated
``table_id``s are ever referenced. No LLM text or raw SQL is interpolated.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Select, and_, asc, desc, func, literal, literal_column, or_, select

from relay.models.structured import StructuredRecord
from relay.structured.query.casting import (
    currency_symbol_conflicts_with_code,
    embedded_currency_symbol,
    escape_like,
    is_ambiguous_currency_cell,
    is_blank,
    is_formula,
    normalized_currency_code,
    raw_cell,
    safe_boolean,
    safe_date,
    safe_integer,
    safe_numeric,
    slash_date_classification,
    time_bucket,
    trimmed_cell,
)
from relay.structured.query.catalog import CatalogColumn
from relay.structured.query.plan import DateOrder, DateRangeFilter, FilterCondition, FilterGroup
from relay.structured.query.validate import (
    MonetaryCheckContext,
    ResolvedAggregation,
    ResolvedSelection,
    ValidatedPlan,
)


@dataclass(frozen=True)
class CompiledQuery:
    main_select: Select
    matched_count_select: Select
    grouped_count_select: Select | None
    fanout_checks: tuple[tuple[str, str, Select], ...]
    date_ambiguity_checks: tuple[tuple[str, str, Select], ...]
    currency_checks: tuple[tuple[MonetaryCheckContext, Select, Select], ...]
    exclusion_checks: tuple[tuple[str, str, Select], ...]


def compile_plan(
    validated: ValidatedPlan,
    workspace_id: UUID,
    *,
    effective_date_order: DateOrder | None = None,
) -> CompiledQuery:
    plan = validated.plan
    date_order = effective_date_order if effective_date_order is not None else plan.date_order

    aliases = _build_aliases(validated)
    from_clause = _build_from_clause(validated, aliases, workspace_id)
    where_clauses = _build_where_clauses(validated, aliases, workspace_id, date_order)

    # Projection and grouping expressions.
    select_columns: list[ColumnElement] = []
    pos_by_key: dict[str, int] = {}
    pos_by_column_id: dict[str, int] = {}
    pos_by_sig: dict[tuple[UUID, UUID, str | None], int] = {}
    group_by_positions: list[ColumnElement] = []
    group_by_exprs: list[ColumnElement] = []

    for sel in validated.selections:
        expr = _selection_expr(sel, aliases[sel.table.id], date_order)
        labeled = expr.label(sel.output_key)
        select_columns.append(labeled)
        position = len(select_columns)
        pos_by_key[sel.output_key] = position
        pos_by_column_id[str(sel.column.id)] = position
        pos_by_sig[(sel.table.id, sel.column.id, sel.spec.time_grain)] = position

    for grouped in validated.group_by:
        sig = (grouped.table.id, grouped.column.id, grouped.spec.time_grain)
        position = pos_by_sig[sig]
        group_by_positions.append(literal_column(str(position)))
        group_by_exprs.append(_selection_expr(grouped, aliases[grouped.table.id], date_order))

    for agg in validated.aggregations:
        expr = _aggregation_expr(agg, aliases[agg.table.id], date_order)
        select_columns.append(expr.label(agg.output_key))
        pos_by_key[agg.output_key] = len(select_columns)

    main_stmt = select(*select_columns).select_from(from_clause)
    if where_clauses:
        main_stmt = main_stmt.where(*where_clauses)
    if group_by_positions:
        main_stmt = main_stmt.group_by(*group_by_positions)

    order_clauses: list[ColumnElement] = []
    for sort_spec in plan.sort:
        target_pos = pos_by_key.get(sort_spec.target)
        if target_pos is None:
            target_pos = pos_by_column_id.get(sort_spec.target)
        if target_pos is None:
            continue
        target_col = literal_column(str(target_pos))
        order_clauses.append(
            desc(target_col).nulls_last() if sort_spec.direction == "desc" else asc(target_col).nulls_last()
        )
    if not order_clauses and not validated.aggregations and not group_by_positions:
        order_clauses.append(asc(aliases[validated.source_table.id].c.row_index))
    if order_clauses:
        main_stmt = main_stmt.order_by(*order_clauses)

    # Fetch limit + 1 to accurately report truncation.
    main_stmt = main_stmt.limit(plan.limit + 1)

    matched_count_stmt = select(func.count()).select_from(from_clause)
    if where_clauses:
        matched_count_stmt = matched_count_stmt.where(*where_clauses)

    grouped_count_stmt: Select | None = None
    if group_by_exprs:
        grouped_sub = select(*[expr.label(f"g_{idx}") for idx, expr in enumerate(group_by_exprs)]).select_from(
            from_clause
        )
        if where_clauses:
            grouped_sub = grouped_sub.where(*where_clauses)
        grouped_sub = grouped_sub.group_by(
            *[literal_column(str(idx)) for idx in range(1, len(group_by_exprs) + 1)]
        ).subquery()
        grouped_count_stmt = select(func.count()).select_from(grouped_sub)

    # Dynamic fan-out checks on every joined dimension table (catches trimmed duplicates).
    fanout_checks: list[tuple[str, str, Select]] = []
    for join in validated.joins:
        right_alias = StructuredRecord.__table__.alias(f"fanout_{join.right_table.position}")
        key_expr = trimmed_cell(raw_cell(right_alias, join.right_column.ordinal))
        check_stmt = (
            select(key_expr.label("dup_key"), func.count().label("cnt"))
            .select_from(right_alias)
            .where(
                right_alias.c.workspace_id == workspace_id,
                right_alias.c.table_id == join.right_table.id,
                ~is_blank(raw_cell(right_alias, join.right_column.ordinal)),
            )
            .group_by(key_expr)
            .having(func.count() > 1)
            .limit(1)
        )
        fanout_checks.append((join.right_table.name, join.right_column.source_name, check_stmt))

    # Dynamic ambiguous slash-date checks on every temporal column used in filters/grouping/sorting/min/max.
    date_ambiguity_checks: list[tuple[str, str, Select]] = []
    if date_order is None:
        for table, column in validated.temporal_columns_used:
            probe_alias = StructuredRecord.__table__.alias(f"dateprobe_{column.ordinal}")
            raw = raw_cell(probe_alias, column.ordinal)
            is_ambig, forces_mdy, forces_dmy = slash_date_classification(raw)
            probe_stmt = select(
                func.count().filter(is_ambig).label("ambiguous_count"),
                func.count().filter(forces_mdy).label("mdy_count"),
                func.count().filter(forces_dmy).label("dmy_count"),
            ).select_from(probe_alias).where(
                probe_alias.c.workspace_id == workspace_id,
                probe_alias.c.table_id == table.id,
            )
            date_ambiguity_checks.append((table.name, column.source_name, probe_stmt))

    # Financial currency correctness audits on filtered rows.
    currency_checks: list[tuple[MonetaryCheckContext, Select, Select]] = []
    for ctx in validated.monetary_checks:
        tbl_alias = aliases[ctx.table.id]
        amount_raw = raw_cell(tbl_alias, ctx.amount_column.ordinal)
        amount_num = safe_numeric(amount_raw)
        symbol = embedded_currency_symbol(amount_raw)

        if ctx.currency_column is not None:
            ccy_raw = raw_cell(tbl_alias, ctx.currency_column.ordinal)
            ccy_code = normalized_currency_code(ccy_raw)
            missing_ccy = and_(amount_num.is_not(None), is_blank(ccy_raw))
            ambig_ccy = and_(
                amount_num.is_not(None),
                or_(
                    is_ambiguous_currency_cell(ccy_raw),
                    and_(is_blank(ccy_raw), symbol.in_(("$", "¥"))),
                ),
            )
            invalid_ccy = and_(
                amount_num.is_not(None),
                ~is_blank(ccy_raw),
                ~is_ambiguous_currency_cell(ccy_raw),
                ccy_code.is_(None),
            )
            conflict_ccy = and_(
                amount_num.is_not(None),
                currency_symbol_conflicts_with_code(symbol, ccy_code),
            )
            effective_ccy = ccy_code
        else:
            missing_ccy = and_(amount_num.is_not(None), symbol.is_(None))
            ambig_ccy = and_(amount_num.is_not(None), symbol.in_(("$", "¥")))
            invalid_ccy = literal(False)
            conflict_ccy = literal(False)
            effective_ccy = func.nullif(func.nullif(symbol, literal("$")), literal("¥"))

        audit_stmt = select(
            func.count().filter(amount_num.is_not(None)).label("valid_amount_rows"),
            func.count().filter(missing_ccy).label("missing_currency_rows"),
            func.count().filter(ambig_ccy).label("ambiguous_currency_rows"),
            func.count().filter(invalid_ccy).label("invalid_currency_rows"),
            func.count().filter(conflict_ccy).label("conflicting_currency_rows"),
        ).select_from(from_clause)
        if where_clauses:
            audit_stmt = audit_stmt.where(*where_clauses)

        distinct_stmt = (
            select(effective_ccy.label("currency"))
            .select_from(from_clause)
            .where(*where_clauses, amount_num.is_not(None), effective_ccy.is_not(None))
            .distinct()
            .limit(20)
        )
        currency_checks.append((ctx, audit_stmt, distinct_stmt))

    # Exclusion accounting for all numeric / temporal / boolean columns referenced in query.
    exclusion_checks: list[tuple[str, str, Select]] = []
    seen_excl: set[tuple[UUID, UUID]] = set()
    for table, column in validated.referenced_columns:
        key = (table.id, column.id)
        if key in seen_excl:
            continue
        if not (column.is_numeric or column.is_temporal or column.is_boolean):
            continue
        seen_excl.add(key)
        tbl_alias = aliases[table.id]
        raw = raw_cell(tbl_alias, column.ordinal)
        formula_pred = is_formula(raw)
        blank_pred = is_blank(raw)

        if column.is_numeric:
            parsed = safe_integer(raw) if column.inferred_type == "integer" else safe_numeric(raw)
            invalid_num = and_(~blank_pred, ~formula_pred, parsed.is_(None))
            invalid_date = literal(False)
            invalid_bool = literal(False)
        elif column.is_temporal:
            parsed = safe_date(raw, date_order=date_order)
            invalid_num = literal(False)
            invalid_date = and_(~blank_pred, ~formula_pred, parsed.is_(None))
            invalid_bool = literal(False)
        else:
            parsed = safe_boolean(raw)
            invalid_num = literal(False)
            invalid_date = literal(False)
            invalid_bool = and_(~blank_pred, ~formula_pred, parsed.is_(None))

        excl_stmt = select(
            func.count().filter(blank_pred).label("null_or_empty"),
            func.count().filter(formula_pred).label("formula_cells"),
            func.count().filter(invalid_num).label("invalid_numeric"),
            func.count().filter(invalid_date).label("invalid_date"),
            func.count().filter(invalid_bool).label("invalid_boolean"),
        ).select_from(from_clause)
        if where_clauses:
            excl_stmt = excl_stmt.where(*where_clauses)
        exclusion_checks.append((table.name, column.source_name, excl_stmt))

    return CompiledQuery(
        main_select=main_stmt,
        matched_count_select=matched_count_stmt,
        grouped_count_select=grouped_count_stmt,
        fanout_checks=tuple(fanout_checks),
        date_ambiguity_checks=tuple(date_ambiguity_checks),
        currency_checks=tuple(currency_checks),
        exclusion_checks=tuple(exclusion_checks),
    )


def _build_aliases(validated: ValidatedPlan) -> dict[UUID, Any]:
    aliases: dict[UUID, Any] = {
        validated.source_table.id: StructuredRecord.__table__.alias("src"),
    }
    for index, join in enumerate(validated.joins, start=1):
        aliases[join.right_table.id] = StructuredRecord.__table__.alias(f"j{index}")
    return aliases


def _build_from_clause(validated: ValidatedPlan, aliases: dict[UUID, Any], workspace_id: UUID):
    clause = aliases[validated.source_table.id]
    for join in validated.joins:
        left_alias = aliases[join.left_table.id]
        right_alias = aliases[join.right_table.id]
        left_raw = raw_cell(left_alias, join.left_column.ordinal)
        right_raw = raw_cell(right_alias, join.right_column.ordinal)
        on_clause = and_(
            right_alias.c.workspace_id == workspace_id,
            right_alias.c.table_id == join.right_table.id,
            ~is_blank(left_raw),
            ~is_blank(right_raw),
            trimmed_cell(left_raw) == trimmed_cell(right_raw),
        )
        clause = clause.join(
            right_alias,
            on_clause,
            isouter=(join.spec.join_type == "left"),
        )
    return clause


def _build_where_clauses(
    validated: ValidatedPlan,
    aliases: dict[UUID, Any],
    workspace_id: UUID,
    date_order: DateOrder | None,
) -> list[ColumnElement[bool]]:
    src_alias = aliases[validated.source_table.id]
    clauses: list[ColumnElement[bool]] = [
        src_alias.c.workspace_id == workspace_id,
        src_alias.c.table_id == validated.source_table.id,
    ]
    if validated.plan.filters is not None:
        filter_expr = _compile_filter_group(validated.plan.filters, validated, aliases, date_order)
        if filter_expr is not None:
            clauses.append(filter_expr)
    for date_range in validated.plan.date_ranges:
        clauses.append(_compile_date_range(date_range, validated, aliases, date_order))
    return clauses


def _compile_filter_group(
    group: FilterGroup,
    validated: ValidatedPlan,
    aliases: dict[UUID, Any],
    date_order: DateOrder | None,
) -> ColumnElement[bool] | None:
    parts: list[ColumnElement[bool]] = []
    for cond in group.conditions:
        parts.append(_compile_condition(cond, validated, aliases, date_order))
    for sub in group.groups:
        sub_parts = [_compile_condition(cond, validated, aliases, date_order) for cond in sub.conditions]
        if sub_parts:
            parts.append(and_(*sub_parts) if sub.logic == "and" else or_(*sub_parts))
    if not parts:
        return None
    return and_(*parts) if group.logic == "and" else or_(*parts)


def _compile_condition(
    cond: FilterCondition,
    validated: ValidatedPlan,
    aliases: dict[UUID, Any],
    date_order: DateOrder | None,
) -> ColumnElement[bool]:
    table = validated.active_tables[cond.table_id]
    column = table.column_by_id(cond.column_id)
    assert column is not None
    raw = raw_cell(aliases[table.id], column.ordinal)

    if cond.operator == "is_null":
        return is_blank(raw)
    if cond.operator == "is_not_null":
        return ~is_blank(raw)

    if column.is_currency:
        expr = normalized_currency_code(raw)
        if cond.operator == "in":
            targets = [str(v).strip().upper() for v in (cond.values or [])]
            return expr.in_(targets)
        target = str(cond.value).strip().upper()
        return _compare_scalar(expr, cond.operator, target)

    if column.is_numeric:
        expr = safe_integer(raw) if column.inferred_type == "integer" else safe_numeric(raw)
        if cond.operator == "in":
            targets = [Decimal(str(v).strip()) for v in (cond.values or [])]
            return expr.in_(targets)
        target = Decimal(str(cond.value).strip())
        return _compare_scalar(expr, cond.operator, target)

    if column.is_temporal:
        expr = safe_date(raw, date_order=date_order)
        if cond.operator == "in":
            targets = [date.fromisoformat(str(v).strip()) for v in (cond.values or [])]
            return expr.in_(targets)
        target = date.fromisoformat(str(cond.value).strip())
        return _compare_scalar(expr, cond.operator, target)

    if column.is_boolean:
        expr = safe_boolean(raw)
        if cond.operator == "in":
            targets = [_to_bool(v) for v in (cond.values or [])]
            return expr.in_(targets)
        return _compare_scalar(expr, cond.operator, _to_bool(cond.value))

    # Text comparison (case-insensitive trimmed equality / substring / prefix).
    text_expr = trimmed_cell(raw)
    if cond.operator == "eq":
        return and_(~is_blank(raw), func.lower(text_expr) == str(cond.value).strip().lower())
    if cond.operator == "neq":
        return and_(~is_blank(raw), func.lower(text_expr) != str(cond.value).strip().lower())
    if cond.operator == "contains":
        pattern = f"%{escape_like(str(cond.value).strip())}%"
        return and_(~is_blank(raw), text_expr.ilike(pattern, escape="\\"))
    if cond.operator == "starts_with":
        pattern = f"{escape_like(str(cond.value).strip())}%"
        return and_(~is_blank(raw), text_expr.ilike(pattern, escape="\\"))
    if cond.operator == "in":
        targets = [str(v).strip().lower() for v in (cond.values or [])]
        return and_(~is_blank(raw), func.lower(text_expr).in_(targets))
    return _compare_scalar(text_expr, cond.operator, str(cond.value).strip())


def _compile_date_range(
    date_range: DateRangeFilter,
    validated: ValidatedPlan,
    aliases: dict[UUID, Any],
    date_order: DateOrder | None,
) -> ColumnElement[bool]:
    table = validated.active_tables[date_range.table_id]
    column = table.column_by_id(date_range.column_id)
    assert column is not None
    date_expr = safe_date(raw_cell(aliases[table.id], column.ordinal), date_order=date_order)
    parts: list[ColumnElement[bool]] = [date_expr.is_not(None)]
    if date_range.start is not None:
        parts.append(date_expr >= date_range.start if date_range.inclusive else date_expr > date_range.start)
    if date_range.end is not None:
        parts.append(date_expr <= date_range.end if date_range.inclusive else date_expr < date_range.end)
    return and_(*parts)


def _selection_expr(sel: ResolvedSelection, tbl_alias, date_order: DateOrder | None) -> ColumnElement:
    raw = raw_cell(tbl_alias, sel.column.ordinal)
    if sel.spec.time_grain is not None:
        return time_bucket(safe_date(raw, date_order=date_order), sel.spec.time_grain)
    if sel.column.is_currency:
        return normalized_currency_code(raw)
    if sel.column.is_numeric:
        return safe_integer(raw) if sel.column.inferred_type == "integer" else safe_numeric(raw)
    if sel.column.is_temporal:
        return safe_date(raw, date_order=date_order)
    if sel.column.is_boolean:
        return safe_boolean(raw)
    return func.nullif(trimmed_cell(raw), literal(""))


def _aggregation_expr(agg: ResolvedAggregation, tbl_alias, date_order: DateOrder | None) -> ColumnElement:
    fn = agg.spec.function
    if fn == "count":
        if agg.column is None:
            return func.count()
        raw = raw_cell(tbl_alias, agg.column.ordinal)
        value_expr = _typed_value_expr(agg.column, raw, date_order)
        if agg.spec.distinct:
            return func.count(func.distinct(value_expr))
        return func.count(value_expr)

    assert agg.column is not None
    raw = raw_cell(tbl_alias, agg.column.ordinal)
    value_expr = _typed_value_expr(agg.column, raw, date_order)
    if fn == "sum":
        return func.sum(value_expr)
    if fn == "avg":
        return func.avg(value_expr)
    if fn == "min":
        return func.min(value_expr)
    return func.max(value_expr)


def _typed_value_expr(column: CatalogColumn, raw: ColumnElement[str], date_order: DateOrder | None) -> ColumnElement:
    if column.is_currency:
        return normalized_currency_code(raw)
    if column.is_numeric:
        return safe_integer(raw) if column.inferred_type == "integer" else safe_numeric(raw)
    if column.is_temporal:
        return safe_date(raw, date_order=date_order)
    if column.is_boolean:
        return safe_boolean(raw)
    return func.nullif(trimmed_cell(raw), literal(""))


def _compare_scalar(expr: ColumnElement, operator: str, value: Any) -> ColumnElement[bool]:
    if operator == "eq":
        return expr == value
    if operator == "neq":
        return expr != value
    if operator == "gt":
        return expr > value
    if operator == "gte":
        return expr >= value
    if operator == "lt":
        return expr < value
    if operator == "lte":
        return expr <= value
    raise ValueError(f"Unsupported scalar operator: {operator}")


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "yes", "1"}
