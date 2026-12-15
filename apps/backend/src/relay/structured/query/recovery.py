"""One-shot repair of an invalid structured query plan.

A correction is applied only when the question and the catalog identify a single
compatible column or dataset. The repaired plan is not executed here. The caller
validates it again and discards it when that validation fails.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from relay.core.logging import get_logger
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.intelligence import (
    QuestionUnderstanding,
    build_plan,
    policy_question,
)
from relay.structured.query.plan import StructuredQueryPlan, TimeGrain
from relay.structured.query.temporal import date_policy
from relay.structured.query.validate import PlanValidationError

logger = get_logger(__name__)

MAX_RECOVERY_ATTEMPTS = 1

_RECOVERABLE = frozenset(
    {
        "column_not_found",
        "table_not_found",
        "table_not_in_query",
        "incompatible_date_role",
        "missing_transaction_date",
        "invalid_time_grain",
        "incompatible_aggregation",
        "incompatible_operator",
        "invalid_filter_value",
        "invalid_numeric_filter",
        "invalid_date_filter",
    }
)
_CURRENCY_ERRORS = frozenset({"invalid_currency_filter", "ambiguous_currency_filter"})
_BUDGET_OR_OTHER = frozenset(
    {
        "quarterly_allocation",
        "annual_approved_budget",
        "approved_budget",
        "budget_amount",
        "operating_expenses",
        "operating_expenditure",
        "forecast_expenditure",
        "forecasted_expenditure",
        "forecast_spend",
    }
)
_GRAIN = re.compile(r"\b(day|daily|month|monthly|quarter|quarterly|year|yearly)\b", re.IGNORECASE)
_GRAIN_MAP = {
    "day": "day",
    "daily": "day",
    "month": "month",
    "monthly": "month",
    "quarter": "quarter",
    "quarterly": "quarter",
    "year": "year",
    "yearly": "year",
}


@dataclass(frozen=True)
class RecoveryResult:
    candidate: StructuredQueryPlan | None
    attempted: bool
    reason: str
    message: str | None = None
    clarification: bool = False
    options: tuple[str, ...] = ()


def attempt_recovery(
    question: str,
    plan: StructuredQueryPlan,
    error: PlanValidationError,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding | None = None,
) -> RecoveryResult:
    """Return at most one corrected plan. Never executes SQL."""

    if error.code in _CURRENCY_ERRORS:
        return RecoveryResult(None, True, "currency", error.message, clarification=True, options=error.options)
    if error.code not in _RECOVERABLE:
        return RecoveryResult(None, False, "not_recoverable", error.message, clarification=error.clarification, options=error.options)
    if error.code in {"incompatible_operator", "invalid_filter_value", "invalid_numeric_filter", "invalid_date_filter"}:
        return RecoveryResult(
            None,
            True,
            "filter_preserved",
            "I won't drop or rewrite a filter that the question asked for.",
            clarification=True,
        )
    if _unsupported_project_date(understanding, error):
        message = understanding.message if understanding and understanding.message else error.message
        return RecoveryResult(
            None,
            True,
            "unsupported_date",
            message,
            clarification=True,
            options=(understanding.options if understanding else ()) or ("Show total project expenditure",),
        )
    if understanding is not None and understanding.action == "clarify":
        return RecoveryResult(
            None,
            True,
            "ambiguous_intent",
            understanding.message,
            clarification=True,
            options=understanding.options,
        )
    bindings = understanding.bindings if understanding is not None else ()
    if len(bindings) > 1 and error.code in {"table_not_found", "table_not_in_query", "column_not_found"}:
        return RecoveryResult(
            None,
            True,
            "ambiguous_dataset",
            "More than one dataset could answer this, so I won't guess which one to use.",
            clarification=True,
            options=tuple(dict.fromkeys(item.dataset_label for item in bindings)),
        )
    candidate = _candidate(question, plan, error, catalog, understanding)
    if candidate is None:
        reason = "metric_change" if _only_alternative_changes_metric(question, plan, catalog, understanding) else "not_unambiguous"
        message = error.message
        clarification = error.clarification or reason == "metric_change"
        return RecoveryResult(None, True, reason, message, clarification=clarification)
    if not _preserves_requested_filters(plan, candidate, understanding):
        return RecoveryResult(
            None,
            True,
            "filter_preserved",
            "I won't drop a requested filter to make this query run.",
            clarification=True,
        )
    if _changes_metric(candidate, understanding):
        return RecoveryResult(
            None,
            True,
            "metric_change",
            "I won't switch the metric to make this query run.",
            clarification=True,
        )
    if candidate.model_dump(mode="json") == plan.model_dump(mode="json"):
        return RecoveryResult(None, True, "unchanged", error.message)
    logger.info("structured_query_recovery candidate code=%s", error.code)
    return RecoveryResult(candidate, True, error.code)


def _unsupported_project_date(understanding: QuestionUnderstanding | None, error: PlanValidationError) -> bool:
    if understanding is None or understanding.metric_id != "project_expenditure":
        return False
    if error.code not in {"incompatible_date_role", "missing_transaction_date"}:
        return False
    binding = understanding.primary
    return binding is None or binding.date_column is None


def _candidate(
    question: str,
    plan: StructuredQueryPlan,
    error: PlanValidationError,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding | None,
) -> StructuredQueryPlan | None:
    if (
        understanding is not None
        and understanding.action == "answer"
        and understanding.primary is not None
        and not understanding.comparison
    ):
        rebuilt = build_plan(understanding, understanding.primary)
        if rebuilt is not None and not _changes_metric(rebuilt, understanding):
            return rebuilt
    if error.code in {"table_not_found", "table_not_in_query"}:
        return _retarget_single_table(question, plan, catalog, understanding)
    if error.code == "column_not_found":
        return _replace_missing_columns(question, plan, catalog, understanding)
    if error.code in {"incompatible_date_role", "missing_transaction_date", "invalid_time_grain"}:
        return _repair_date(question, plan, catalog, understanding, error.code)
    if error.code == "incompatible_aggregation":
        return _repair_aggregation(question, plan, catalog, understanding)
    if error.code in {"incompatible_operator", "invalid_filter_value", "invalid_numeric_filter", "invalid_date_filter"}:
        return None
    return None


def _retarget_single_table(
    question: str,
    plan: StructuredQueryPlan,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding | None,
) -> StructuredQueryPlan | None:
    if understanding is None or understanding.primary is None:
        tables = catalog.tables
        if len(tables) != 1:
            return None
        table = tables[0]
    else:
        table = understanding.primary.table
    if _changes_metric_table(question, table):
        return None
    mapping = _column_mapping(plan, table, question, understanding)
    if mapping is None:
        return None
    mapping[plan.source.table_id] = table.id
    dumped = _replace_ids(plan.model_dump(mode="python"), mapping)
    dumped["source"]["dataset_id"] = table.dataset_id
    dumped["source"]["table_id"] = table.id
    try:
        return StructuredQueryPlan.model_validate(dumped)
    except ValueError:
        return None


def _replace_missing_columns(
    question: str,
    plan: StructuredQueryPlan,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding | None,
) -> StructuredQueryPlan | None:
    table = catalog.table_by_id(plan.source.table_id)
    if table is None:
        return _retarget_single_table(question, plan, catalog, understanding)
    mapping = _column_mapping(plan, table, question, understanding)
    if not mapping:
        return None
    try:
        return StructuredQueryPlan.model_validate(_replace_ids(plan.model_dump(mode="python"), mapping))
    except ValueError:
        return None


def _repair_date(
    question: str,
    plan: StructuredQueryPlan,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding | None,
    code: str,
) -> StructuredQueryPlan | None:
    table = catalog.table_by_id(plan.source.table_id)
    if table is None:
        return None
    allowed = _allowed_dates(question, table, understanding)
    if len(allowed) != 1:
        return None
    target = allowed[0]
    grain = _question_grain(question) or _plan_grain(plan)
    if grain is None and code == "missing_transaction_date":
        return None
    mapping: dict[UUID, UUID] = {}
    dumped = plan.model_dump(mode="python")
    for bucket in ("select", "group_by"):
        for item in dumped[bucket]:
            column = table.column_by_id(item["column_id"])
            if column is None or (column.is_temporal and column.id != target.id):
                item["column_id"] = target.id
                if grain and item.get("time_grain") not in {None, grain} and _plan_grain(plan) not in {None, grain}:
                    return None
                if grain:
                    item["time_grain"] = grain
    for item in dumped["date_ranges"]:
        column = table.column_by_id(item["column_id"])
        if column is None or column.id != target.id:
            item["column_id"] = target.id
    if code == "missing_transaction_date" and grain and not any(item["column_id"] == target.id for item in dumped["group_by"]):
        dumped["select"].append({"table_id": table.id, "column_id": target.id, "alias": "period", "time_grain": grain})
        dumped["group_by"].append({"table_id": table.id, "column_id": target.id, "alias": "period", "time_grain": grain})
    try:
        return StructuredQueryPlan.model_validate(dumped)
    except ValueError:
        return None


def _repair_aggregation(
    question: str,
    plan: StructuredQueryPlan,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding | None,
) -> StructuredQueryPlan | None:
    if understanding is not None and understanding.aggregation == "count":
        return None
    table = catalog.table_by_id(plan.source.table_id)
    if table is None or understanding is None or understanding.primary is None or understanding.primary.measure is None:
        return None
    if understanding.primary.table.id != table.id:
        return None
    dumped = plan.model_dump(mode="python")
    for item in dumped["aggregations"]:
        if item["function"] == "count":
            continue
        if item["function"] not in {"sum", "avg", "min", "max"}:
            return None
        item["column_id"] = understanding.primary.measure.id
        item["table_id"] = table.id
    try:
        return StructuredQueryPlan.model_validate(dumped)
    except ValueError:
        return None


def _column_mapping(
    plan: StructuredQueryPlan,
    table: CatalogTable,
    question: str,
    understanding: QuestionUnderstanding | None,
) -> dict[UUID, UUID] | None:
    missing = [column_id for column_id in _column_ids(plan) if table.column_by_id(column_id) is None]
    if not missing:
        return {}
    measure = _single_measure(question, table, understanding)
    date_columns = _allowed_dates(question, table, understanding)
    date_column = date_columns[0] if len(date_columns) == 1 else None
    currency = table.currency_columns()
    currency_column = currency[0] if len(currency) == 1 else None
    mapping: dict[UUID, UUID] = {}
    dumped = plan.model_dump(mode="python")
    aggregation_ids = {item["column_id"] for item in dumped["aggregations"] if item.get("column_id")}
    temporal_ids = {
        item["column_id"]
        for bucket in ("select", "group_by")
        for item in dumped[bucket]
        if item.get("time_grain")
    }
    temporal_ids.update(item["column_id"] for item in dumped["date_ranges"])
    for column_id in missing:
        if column_id in aggregation_ids or column_id in {
            item["column_id"]
            for item in dumped["aggregations"]
            if item.get("column_id") == column_id
        }:
            if measure is None:
                return None
            mapping[column_id] = measure.id
        elif column_id in temporal_ids:
            if date_column is None:
                return None
            mapping[column_id] = date_column.id
        elif currency_column is not None and _filter_looks_like_currency(dumped, column_id):
            mapping[column_id] = currency_column.id
        elif measure is not None and _filter_is_numeric(dumped, column_id):
            mapping[column_id] = measure.id
        else:
            return None
    return mapping


def _single_measure(
    question: str,
    table: CatalogTable,
    understanding: QuestionUnderstanding | None,
) -> CatalogColumn | None:
    if understanding is not None and understanding.primary is not None and understanding.primary.measure is not None:
        if understanding.primary.table.id == table.id:
            return understanding.primary.measure
    numeric = [column for column in table.columns if column.is_numeric and not column.is_currency]
    policy = date_policy(question)
    if policy is not None and policy.metric in {"expenditure", "project expenditure"}:
        numeric = [column for column in numeric if _stem(column) not in _BUDGET_OR_OTHER]
    if len(numeric) == 1:
        return numeric[0]
    return None


def _allowed_dates(
    question: str,
    table: CatalogTable,
    understanding: QuestionUnderstanding | None,
) -> list[CatalogColumn]:
    if understanding is not None and understanding.primary is not None and understanding.primary.date_column is not None:
        if understanding.primary.table.id == table.id:
            return [understanding.primary.date_column]
    policy = date_policy(policy_question(understanding.metric_id, understanding.grain) if understanding and understanding.metric_id else question)
    roles = policy.allowed_roles if policy is not None else None
    if roles is None:
        found = [column for column in table.columns if column.is_temporal]
    else:
        found = [column for column in table.columns if column.semantic_role in roles]
    return found


def _changes_metric(candidate: StructuredQueryPlan, understanding: QuestionUnderstanding | None) -> bool:
    if understanding is None or understanding.primary is None or understanding.primary.measure is None:
        return False
    measure_id = understanding.primary.measure.id
    for aggregation in candidate.aggregations:
        if aggregation.function == "count" or aggregation.column_id is None:
            continue
        if aggregation.column_id != measure_id:
            return True
    return False


def _changes_metric_table(question: str, table: CatalogTable) -> bool:
    policy = date_policy(question)
    if policy is None or policy.metric not in {"expenditure", "project expenditure"}:
        return False
    numeric = [column for column in table.columns if column.is_numeric and not column.is_currency]
    useful = [column for column in numeric if _stem(column) not in _BUDGET_OR_OTHER]
    return bool(numeric) and not useful


def _only_alternative_changes_metric(
    question: str,
    plan: StructuredQueryPlan,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding | None,
) -> bool:
    table = catalog.table_by_id(plan.source.table_id)
    if table is None:
        return False
    policy = date_policy(question)
    if policy is None or policy.metric not in {"expenditure", "project expenditure"}:
        return False
    numeric = [column for column in table.columns if column.is_numeric and not column.is_currency]
    return bool(numeric) and all(_stem(column) in _BUDGET_OR_OTHER for column in numeric)


def _preserves_requested_filters(
    original: StructuredQueryPlan,
    candidate: StructuredQueryPlan,
    understanding: QuestionUnderstanding | None,
) -> bool:
    present = _value_pairs(candidate)
    if understanding is not None and understanding.filters:
        for item in understanding.filters:
            if item.kind in {"period", "fiscal_year", "fiscal_quarter"}:
                continue
            pair = (item.operator, _norm(item.value))
            if pair not in present:
                return False
        if understanding.period_start is not None:
            covered = any(
                item.start == understanding.period_start and item.end == understanding.period_end
                for item in candidate.date_ranges
            )
            fiscal = any(pair[0] == "eq" and pair[1] == str(understanding.period_start.year) for pair in present)
            if not covered and not fiscal and understanding.primary is not None and understanding.primary.date_column is not None:
                return False
        return True
    for pair in _value_pairs(original):
        if pair not in present:
            return False
    return True


def _value_pairs(plan: StructuredQueryPlan) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    if plan.filters is not None:
        for condition in plan.filters.all_conditions():
            found.add((condition.operator, _norm(condition.value)))
    return found


def _norm(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _column_ids(plan: StructuredQueryPlan) -> set[UUID]:
    found: set[UUID] = set()
    for item in (*plan.select, *plan.group_by):
        found.add(item.column_id)
    for item in plan.aggregations:
        if item.column_id is not None:
            found.add(item.column_id)
    if plan.filters is not None:
        for condition in plan.filters.all_conditions():
            found.add(condition.column_id)
    for item in plan.date_ranges:
        found.add(item.column_id)
    return found


def _filter_looks_like_currency(dumped: dict, column_id: UUID) -> bool:
    for condition in _raw_conditions(dumped):
        if condition.get("column_id") == column_id and isinstance(condition.get("value"), str):
            if len(condition["value"].strip()) == 3 and condition["value"].strip().isalpha():
                return True
    return False


def _filter_is_numeric(dumped: dict, column_id: UUID) -> bool:
    for condition in _raw_conditions(dumped):
        if condition.get("column_id") == column_id and condition.get("operator") in {"gt", "gte", "lt", "lte"}:
            return True
    return False


def _raw_conditions(dumped: dict) -> list[dict]:
    filters = dumped.get("filters") or {}
    return list(filters.get("conditions") or [])


def _question_grain(question: str) -> TimeGrain | None:
    match = _GRAIN.search(question)
    if match is None:
        return None
    value = _GRAIN_MAP[match.group(1).lower()]
    if value in {"day", "month", "quarter", "year"}:
        return value  # type: ignore[return-value]
    return None


def _plan_grain(plan: StructuredQueryPlan) -> TimeGrain | None:
    for item in (*plan.select, *plan.group_by):
        if item.time_grain is not None:
            return item.time_grain
    return None


def _stem(column: CatalogColumn) -> str:
    name = column.source_name.strip().lower()
    stem, separator, suffix = name.rpartition("_")
    if separator and len(suffix) == 3 and suffix.isalpha():
        return stem
    return name


def _replace_ids(value: object, mapping: dict[UUID, UUID]) -> object:
    if isinstance(value, UUID):
        return mapping.get(value, value)
    if isinstance(value, dict):
        return {key: _replace_ids(item, mapping) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_ids(item, mapping) for item in value]
    return value
