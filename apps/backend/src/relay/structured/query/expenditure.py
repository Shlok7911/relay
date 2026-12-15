"""Deterministic multi-source expenditure extremes.

Unscoped highest and lowest expenditure questions are planned here, not by a
model. Each distinguishable source and currency is aggregated with a validated
query plan. The winning period is read from the complete grouped SQL rows.
Currencies are never added together, and budget or forecast columns are not
labeled as actual expenditure.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from relay.schemas.structured_query import (
    ColumnRefView,
    DatasetSourceRefView,
    DatasetStatusView,
    ExclusionSummaryView,
    ExecutionMetadataView,
    ResultColumnView,
    StructuredQueryResponse,
)
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.executor import (
    DEFAULT_STATEMENT_TIMEOUT_MS,
    ExecutionResult,
    QueryExecutionError,
    execute_validated_plan,
)
from relay.structured.query.extremes import _number, resolve_grouped_extreme
from relay.structured.query.plan import (
    MAX_LIMIT,
    AggregationSpec,
    ColumnSelection,
    FilterCondition,
    FilterGroup,
    StructuredQueryPlan,
    TableRef,
)
from relay.structured.query.temporal import check_temporal_compatibility
from relay.structured.query.validate import PlanValidationError, ValidatedPlan, validate_plan

ExpenditureMode = Literal["expenditure", "forecast", "operating"]
PeriodGrain = Literal["quarter", "month", "year"]

_EXPENDITURE = re.compile(
    r"\b(expenditure|expenditures|spent|spending|expenses|expense)\b",
    re.IGNORECASE,
)
_DOCUMENT = re.compile(
    r"\b(policy|policies|handbook|contract|contracts|sop|document|documents|according)\b",
    re.IGNORECASE,
)
_FORECAST = re.compile(r"\bforecast(?:ed)?\b", re.IGNORECASE)
_OPERATING = re.compile(r"\boperating\b", re.IGNORECASE)
_TOKEN = re.compile(r"[a-z0-9]+")
_GRAIN = {
    "quarter": "quarter",
    "quarters": "quarter",
    "month": "month",
    "months": "month",
    "year": "year",
    "years": "year",
}
_ISO = frozenset(
    {
        "AED",
        "AUD",
        "BHD",
        "BRL",
        "CAD",
        "CHF",
        "CNY",
        "CZK",
        "DKK",
        "EUR",
        "GBP",
        "HKD",
        "HUF",
        "IDR",
        "ILS",
        "INR",
        "JPY",
        "KRW",
        "KWD",
        "MXN",
        "MYR",
        "NOK",
        "NZD",
        "OMR",
        "PHP",
        "PLN",
        "QAR",
        "SAR",
        "SEK",
        "SGD",
        "THB",
        "TRY",
        "USD",
        "ZAR",
    }
)
_STOP = frozenset(
    {
        "a",
        "actual",
        "actuals",
        "amount",
        "amounts",
        "an",
        "and",
        "be",
        "been",
        "being",
        "by",
        "data",
        "dataset",
        "datasets",
        "did",
        "do",
        "does",
        "expense",
        "expenses",
        "expenditure",
        "expenditures",
        "for",
        "from",
        "greatest",
        "had",
        "has",
        "have",
        "highest",
        "in",
        "it",
        "its",
        "largest",
        "least",
        "lowest",
        "maximum",
        "me",
        "minimum",
        "month",
        "months",
        "most",
        "of",
        "on",
        "or",
        "our",
        "please",
        "quarter",
        "quarters",
        "record",
        "recorded",
        "records",
        "sheet",
        "show",
        "smallest",
        "source",
        "sources",
        "spent",
        "spending",
        "table",
        "tell",
        "that",
        "the",
        "these",
        "this",
        "those",
        "to",
        "top",
        "total",
        "totals",
        "us",
        "use",
        "using",
        "was",
        "we",
        "were",
        "what",
        "which",
        "with",
        "year",
        "years",
    }
)
_EXPENDITURE_DATES = frozenset({"transaction_date", "expense_date"})
_ACTUAL_HEADERS = {
    "actual_expenditure": "actual expenditure",
    "actual_spend": "actual expenditure",
    "actual_spending": "actual expenditure",
}
_FORECAST_HEADERS = {
    "forecast_expenditure": "forecast expenditure",
    "forecasted_expenditure": "forecast expenditure",
    "forecast_spend": "forecast expenditure",
}
_BUDGET_HEADERS = {
    "quarterly_allocation": "budget allocation",
    "annual_approved_budget": "budget allocation",
    "approved_budget": "budget allocation",
    "budget_amount": "budget allocation",
}
_OPERATING_HEADERS = {
    "operating_expenses": "operating expenses",
    "operating_expenditure": "operating expenses",
}
_NOT_RECORDED = "Not recorded"

ExecutePlan = Callable[[Session, UUID, ValidatedPlan], ExecutionResult]


@dataclass(frozen=True)
class ExpenditureScope:
    direction: str
    grain: PeriodGrain
    currencies: tuple[str, ...]
    mode: ExpenditureMode
    residual: tuple[str, ...]


@dataclass(frozen=True)
class ExpenditureSource:
    table: CatalogTable
    metric_kind: str
    metric_label: str
    amount: CatalogColumn
    currency_column: CatalogColumn | None
    fixed_currency: str | None
    period_date: CatalogColumn | None
    period_year: CatalogColumn | None
    period_quarter: CatalogColumn | None


@dataclass(frozen=True)
class ExpenditureClassification:
    sources: tuple[ExpenditureSource, ...]
    notes: tuple[str, ...]
    ambiguous: tuple[str, ...]


def parse_expenditure_extreme(question: str) -> ExpenditureScope | None:
    """Recognize a grouped expenditure extreme, or return None when it is not one.

    A document cue keeps the question on the normal router. Extra words stay in
    ``residual`` so a department or vendor filter is not dropped.
    """

    text = question.strip()
    if not text or _DOCUMENT.search(text):
        return None
    direction = _direction(text)
    if direction is None or _EXPENDITURE.search(text) is None:
        return None
    tokens = _tokens(text)
    grains = {_GRAIN[token] for token in tokens if token in _GRAIN}
    if len(grains) != 1:
        return None
    grain: PeriodGrain = next(iter(grains))  # type: ignore[assignment]
    currencies = tuple(dict.fromkeys(token.upper() for token in tokens if token.upper() in _ISO))
    mode: ExpenditureMode = "expenditure"
    consumed = set()
    if _FORECAST.search(text):
        mode = "forecast"
        consumed.update({"forecast", "forecasted"})
    elif _OPERATING.search(text):
        mode = "operating"
        consumed.add("operating")
    residual = tuple(
        token
        for token in tokens
        if token not in _STOP and token.upper() not in _ISO and token not in consumed
    )
    return ExpenditureScope(
        direction=direction,
        grain=grain,
        currencies=currencies,
        mode=mode,
        residual=residual,
    )


def can_calculate_expenditure_extreme(question: str, catalog: WorkspaceCatalog) -> bool:
    """True when the question can be answered without a capability-router call."""

    scope = parse_expenditure_extreme(question)
    if scope is None:
        return False
    return not _unexplained_residuals(question, scope, catalog)


def try_answer_expenditure_extremes(
    session: Session,
    workspace_id: UUID,
    question: str,
    catalog: WorkspaceCatalog,
    *,
    started: float,
    timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
    execute: ExecutePlan | None = None,
) -> StructuredQueryResponse | None:
    """Answer a plain expenditure extreme, or return None so the planner can run."""

    scope = parse_expenditure_extreme(question)
    if scope is None or _unexplained_residuals(question, scope, catalog):
        return None

    classification = classify_expenditure_sources(catalog, scope)
    mentioned = _mentioned_tables(question, catalog.tables)
    sources = classification.sources
    if mentioned is not None:
        mentioned_ids = {table.id for table in mentioned}
        sources = tuple(source for source in sources if source.table.id in mentioned_ids)
        if not sources:
            named = ", ".join(dict.fromkeys(table.dataset_name for table in mentioned))
            return _clarification(
                question,
                catalog,
                started,
                timeout_ms,
                (
                    f"{named} does not have a distinguishable expenditure metric and "
                    f"{scope.grain} for this question."
                ),
                options=tuple(dict.fromkeys(table.dataset_name for table in mentioned)),
            )

    notes = list(classification.notes)
    if not sources and classification.ambiguous:
        listed = "; ".join(classification.ambiguous)
        return _clarification(
            question,
            catalog,
            started,
            timeout_ms,
            (
                "More than one column could be the expenditure metric, and their meanings "
                f"are not distinct enough to choose one: {listed}."
            ),
            options=tuple(classification.ambiguous[:8]),
        )
    notes.extend(
        f"Not used because the expenditure metric is ambiguous: {item}."
        for item in classification.ambiguous
    )
    if not sources:
        detail = " ".join(notes) if notes else (
            "No queryable dataset has a distinguishable expenditure amount and a "
            f"{scope.grain} dimension."
        )
        return _finished_response(
            question=question,
            catalog=catalog,
            started=started,
            timeout_ms=timeout_ms,
            status="unsupported",
            answer=detail,
            interpreted_intent=_intent(scope),
        )

    runner = execute if execute is not None else execute_validated_plan
    bullets: list[str] = []
    winner_rows: list[dict[str, object]] = []
    datasets: list[DatasetSourceRefView] = []
    columns: list[ColumnRefView] = []
    filters: list[str] = []
    warnings: list[str] = []
    exclusions = ExclusionSummaryView()
    matched = 0
    truncated = False
    for source in sources:
        if scope.currencies and source.fixed_currency and source.fixed_currency not in scope.currencies:
            notes.append(
                f"{_display_name(source.table)} {source.metric_label} is {source.fixed_currency}. "
                "It was not converted or included in "
                + ", ".join(scope.currencies)
                + "."
            )
            continue
        if scope.currencies and source.currency_column is None and source.fixed_currency is None:
            notes.append(
                f"{_display_name(source.table)} {source.metric_label} has no currency column. "
                "It was not included in " + ", ".join(scope.currencies) + "."
            )
            continue
        try:
            plan = _plan_for_source(source, scope)
            validated = validate_plan(plan, catalog)
            if source.period_date is not None:
                check_temporal_compatibility(question, validated)
            result = runner(session, workspace_id, validated)
        except PlanValidationError as exc:
            notes.append(f"{_display_name(source.table)} could not be queried: {exc.message}")
            continue
        except QueryExecutionError as exc:
            notes.append(f"{_display_name(source.table)} could not be queried: {exc.message}")
            continue
        datasets.extend(_datasets_used(validated))
        columns.extend(_columns_used(validated))
        filters.extend(validated.applied_filters)
        warnings.extend(validated.warnings)
        warnings.extend(result.warnings)
        exclusions = _merge_exclusions(exclusions, result)
        matched += result.matched_record_count
        if result.truncated:
            truncated = True
            notes.append(
                f"{_display_name(source.table)} returned a truncated grouped result, so its "
                f"{'highest' if scope.direction == 'max' else 'lowest'} {scope.grain} was not chosen."
            )
            continue
        source_bullets, source_rows = _winners_for_source(question, source, scope, result.rows)
        bullets.extend(source_bullets)
        winner_rows.extend(source_rows)

    if not bullets and notes:
        return _finished_response(
            question=question,
            catalog=catalog,
            started=started,
            timeout_ms=timeout_ms,
            status="unsupported",
            answer=" ".join(notes),
            interpreted_intent=_intent(scope),
            warnings=warnings,
            exclusions=exclusions,
            truncated=truncated,
        )

    answer = _compose(scope, bullets, notes)
    return _finished_response(
        question=question,
        catalog=catalog,
        started=started,
        timeout_ms=timeout_ms,
        status="answered",
        answer=answer,
        interpreted_intent=_intent(scope),
        datasets=datasets,
        columns=columns,
        filters=filters,
        warnings=warnings,
        exclusions=exclusions,
        rows=winner_rows,
        matched=matched,
        truncated=truncated,
        deterministic=True,
    )


def classify_expenditure_sources(
    catalog: WorkspaceCatalog,
    scope: ExpenditureScope,
) -> ExpenditureClassification:
    """Choose sources from column roles and headers, not from dataset names alone."""

    sources: list[ExpenditureSource] = []
    notes: list[str] = []
    ambiguous: list[str] = []
    failed = [
        entry.dataset_name
        for entry in catalog.unavailable_datasets()
        if entry.availability == "failed"
    ]
    if failed:
        notes.append("Excluded failed dataset(s) from querying: " + ", ".join(failed) + ".")

    for table in catalog.tables:
        found, table_notes, table_ambiguous = _classify_table(table, scope)
        sources.extend(found)
        notes.extend(table_notes)
        ambiguous.extend(table_ambiguous)
    return ExpenditureClassification(
        sources=tuple(sources),
        notes=tuple(dict.fromkeys(notes)),
        ambiguous=tuple(dict.fromkeys(ambiguous)),
    )


def _classify_table(
    table: CatalogTable,
    scope: ExpenditureScope,
) -> tuple[list[ExpenditureSource], list[str], list[str]]:
    period = _period_columns(table, scope.grain)
    if period == "ambiguous":
        return [], [], [f"{_display_name(table)} has more than one expenditure date"]
    actual_headers = _header_columns(table, _ACTUAL_HEADERS)
    forecast_headers = _header_columns(table, _FORECAST_HEADERS)
    budget_headers = _header_columns(table, _BUDGET_HEADERS)
    operating_headers = _header_columns(table, _OPERATING_HEADERS)
    ledger_amounts = _ledger_amounts(table)
    notes: list[str] = []
    ambiguous: list[str] = []
    selected: list[ExpenditureSource] = []

    def add_columns(
        columns: Sequence[tuple[CatalogColumn, str, str | None]],
        *,
        kind: str,
        label: str,
    ) -> None:
        if not columns:
            return
        if len(columns) > 1 and len({item[2] for item in columns}) < len(columns):
            names = ", ".join(column.source_name for column, _label, _currency in columns)
            ambiguous.append(f"{_display_name(table)} ({names})")
            return
        if period is None:
            notes.append(
                f"{_display_name(table)} has {label} but no {scope.grain} dimension, so it was not used."
            )
            return
        date_column, year_column, quarter_column = period
        for column, column_label, fixed_currency in columns:
                selected.append(
                    ExpenditureSource(
                        table=table,
                        metric_kind=kind,
                        metric_label=column_label,
                        amount=column,
                        currency_column=None if fixed_currency else _currency_column(table),
                        fixed_currency=fixed_currency,
                        period_date=date_column,
                        period_year=year_column,
                        period_quarter=quarter_column,
                    )
                )

    if scope.mode == "forecast":
        add_columns(
            [(column, label, currency) for column, label, currency in forecast_headers],
            kind="forecast_expenditure",
            label="forecast expenditure",
        )
    elif scope.mode == "operating":
        add_columns(
            [(column, label, currency) for column, label, currency in operating_headers],
            kind="operating_expenses",
            label="operating expenses",
        )
    else:
        if ledger_amounts and actual_headers:
            names = ", ".join(
                [column.source_name for column in ledger_amounts]
                + [column.source_name for column, _label, _currency in actual_headers]
            )
            ambiguous.append(f"{_display_name(table)} ({names})")
        elif ledger_amounts:
            if len(ledger_amounts) > 1:
                names = ", ".join(column.source_name for column in ledger_amounts)
                ambiguous.append(f"{_display_name(table)} ({names})")
            elif period is None:
                notes.append(
                    f"{_display_name(table)} has an amount but no {scope.grain} expenditure date, "
                    "so it was not used."
                )
            else:
                date_column, year_column, quarter_column = period
                selected.append(
                    ExpenditureSource(
                        table=table,
                        metric_kind="actual_expenditure",
                        metric_label="actual expenditure",
                        amount=ledger_amounts[0],
                        currency_column=_currency_column(table),
                        fixed_currency=None,
                        period_date=date_column,
                        period_year=year_column,
                        period_quarter=quarter_column,
                    )
                )
        elif actual_headers:
            add_columns(
                [(column, "actual expenditure", currency) for column, _label, currency in actual_headers],
                kind="actual_expenditure",
                label="actual expenditure",
            )
        if operating_headers:
            add_columns(
                [(column, label, currency) for column, label, currency in operating_headers],
                kind="operating_expenses",
                label="operating expenses",
            )

    if scope.mode == "expenditure":
        if budget_headers and not any(item.metric_kind == "budget_allocation" for item in selected):
            labels = ", ".join(column.source_name for column, _label, _currency in budget_headers)
            notes.append(
                f"{_display_name(table)} column {labels} is budget allocation, not actual expenditure."
            )
        if forecast_headers:
            labels = ", ".join(column.source_name for column, _label, _currency in forecast_headers)
            notes.append(
                f"{_display_name(table)} column {labels} is forecast expenditure, not actual expenditure."
            )
    if selected and scope.mode == "expenditure":
        ignored = [
            column.source_name
            for column in table.columns
            if _money_stem(column)[0] in {"revenue", "cost_of_services", "capex", "gross_profit", "ebitda", "net_income"}
            or column.source_name.lower().startswith(("revenue_", "capex_", "cost_of_services_"))
        ]
        if ignored:
            notes.append(
                f"{_display_name(table)} columns {', '.join(ignored)} were not treated as expenditure."
            )
    if (
        not selected
        and not ambiguous
        and _currency_column(table) is not None
        and any(column.semantic_role == "amount" for column in table.columns)
        and not _expenditure_dates(table)
        and scope.mode == "expenditure"
    ):
        notes.append(
            f"{_display_name(table)} records amounts, but none of its dates are expenditure dates, "
            "so those amounts were not used."
        )
    return selected, notes, ambiguous


def _period_columns(
    table: CatalogTable,
    grain: PeriodGrain,
) -> tuple[CatalogColumn | None, CatalogColumn | None, CatalogColumn | None] | None | Literal["ambiguous"]:
    dates = _expenditure_dates(table)
    if len(dates) > 1:
        return "ambiguous"
    if len(dates) == 1:
        return (dates[0], None, None)
    year = _named(table, "fiscal_year")
    quarter = _named(table, "fiscal_quarter")
    if grain == "quarter" and year is not None and quarter is not None:
        return (None, year, quarter)
    if grain == "year" and year is not None:
        return (None, year, None)
    return None


def _plan_for_source(source: ExpenditureSource, scope: ExpenditureScope) -> StructuredQueryPlan:
    table_id = source.table.id
    selections: list[ColumnSelection] = []
    if source.period_date is not None:
        selections.append(
            ColumnSelection(
                table_id=table_id,
                column_id=source.period_date.id,
                alias="period",
                time_grain=scope.grain,
            )
        )
    else:
        if source.period_year is not None:
            selections.append(
                ColumnSelection(table_id=table_id, column_id=source.period_year.id, alias="period_year")
            )
        if source.period_quarter is not None and scope.grain == "quarter":
            selections.append(
                ColumnSelection(
                    table_id=table_id,
                    column_id=source.period_quarter.id,
                    alias="period_quarter",
                )
            )
    filters: list[FilterCondition] = []
    if source.currency_column is not None and len(scope.currencies) == 1:
        filters.append(
            FilterCondition(
                table_id=table_id,
                column_id=source.currency_column.id,
                operator="eq",
                value=scope.currencies[0],
            )
        )
    elif source.currency_column is not None:
        selections.append(
            ColumnSelection(
                table_id=table_id,
                column_id=source.currency_column.id,
                alias="currency_code",
            )
        )
    return StructuredQueryPlan(
        interpreted_intent=(
            f"Sum {source.metric_label} by {scope.grain}"
            + (f" in {scope.currencies[0]}" if len(scope.currencies) == 1 else " and currency")
        ),
        source=TableRef(dataset_id=source.table.dataset_id, table_id=table_id),
        select=list(selections),
        aggregations=[
            AggregationSpec(
                function="sum",
                table_id=table_id,
                column_id=source.amount.id,
                alias="total_amount",
            )
        ],
        filters=FilterGroup(logic="and", conditions=filters) if filters else None,
        group_by=list(selections),
        limit=MAX_LIMIT,
    )


def _winners_for_source(
    question: str,
    source: ExpenditureSource,
    scope: ExpenditureScope,
    rows: Sequence[Mapping[str, object]],
) -> tuple[list[str], list[dict[str, object]]]:
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in rows:
        currency = _row_currency(row, source, scope)
        if scope.currencies and currency not in scope.currencies:
            continue
        period = _period_label(row)
        amount = _money_text(row.get("total_amount"))
        grouped[currency].append({"period": period, "total_amount": amount})

    if not grouped:
        grouped[_source_currency_label(source)] = []

    bullets: list[str] = []
    winner_rows: list[dict[str, object]] = []
    attribution = _attribution(source.table)
    adjective = "highest" if scope.direction == "max" else "lowest"
    for currency in _currency_order(grouped):
        slice_rows = sorted(grouped[currency], key=lambda item: str(item.get("period") or ""))
        found = resolve_grouped_extreme(question, slice_rows, sources=(attribution,))
        if found is None:
            sentence = (
                f"The {adjective} {scope.grain} could not be read from the grouped {currency} rows."
            )
            labels: tuple[str, ...] = ()
            rendered = None
            tied = False
        else:
            sentence = found.sentence
            labels = found.labels
            rendered = found.rendered
            tied = found.tied
        bullets.append(
            f"{_display_name(source.table)} — {source.metric_label} — {currency}: {sentence}"
        )
        for label in labels:
            winner_rows.append(
                {
                    "source": source.table.dataset_name,
                    "metric": source.metric_label,
                    "currency": currency,
                    "period": label,
                    "amount": rendered,
                    "version": f"version {source.table.version_number}",
                    "tie": "yes" if tied else "no",
                }
            )
    return bullets, winner_rows


def _compose(scope: ExpenditureScope, bullets: Sequence[str], notes: Sequence[str]) -> str:
    title = "Highest expenditure by source" if scope.direction == "max" else "Lowest expenditure by source"
    lines = [title, ""]
    lines.extend(f"- {bullet}" for bullet in bullets)
    visible = [note for note in notes if note]
    if visible:
        lines.extend(["", "Not included"])
        lines.extend(f"- {note}" for note in visible)
    return "\n".join(lines)


def _unexplained_residuals(
    question: str,
    scope: ExpenditureScope,
    catalog: WorkspaceCatalog,
) -> bool:
    if not scope.residual:
        return False
    mentioned = _mentioned_tables(question, catalog.tables)
    if mentioned is None:
        return True
    used: set[str] = set()
    for table in mentioned:
        for label in _labels(table):
            used.update(_tokens(label))
    return any(token not in used for token in scope.residual)


def _mentioned_tables(question: str, tables: Sequence[CatalogTable]) -> tuple[CatalogTable, ...] | None:
    haystack = f" {_normalize(question)} "
    found: list[CatalogTable] = []
    for table in tables:
        for label in _labels(table):
            phrase = _normalize(label)
            if len(phrase) >= 3 and f" {phrase} " in haystack:
                found.append(table)
                break
    if not found:
        return None
    return tuple(found)


def _labels(table: CatalogTable) -> tuple[str, ...]:
    filename = table.filename.rsplit(".", 1)[0] if table.filename else ""
    return tuple(label for label in (table.dataset_name, table.name, filename) if label)


def _direction(question: str) -> str | None:
    from relay.structured.query.extremes import _direction as direction_of

    return direction_of(question)


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _normalize(text: str) -> str:
    return " ".join(_tokens(text))


def _expenditure_dates(table: CatalogTable) -> list[CatalogColumn]:
    return [column for column in table.columns if column.semantic_role in _EXPENDITURE_DATES]


def _ledger_amounts(table: CatalogTable) -> list[CatalogColumn]:
    if not _expenditure_dates(table):
        return []
    return [
        column
        for column in table.columns
        if column.semantic_role == "amount" and "reporting" not in column.source_name.lower()
    ]


def _currency_column(table: CatalogTable) -> CatalogColumn | None:
    columns = table.currency_columns()
    if len(columns) == 1:
        return columns[0]
    return None


def _named(table: CatalogTable, source_name: str) -> CatalogColumn | None:
    found = [column for column in table.columns if column.source_name.lower() == source_name]
    if len(found) == 1:
        return found[0]
    return None


def _header_columns(
    table: CatalogTable,
    headers: Mapping[str, str],
) -> list[tuple[CatalogColumn, str, str | None]]:
    found: list[tuple[CatalogColumn, str, str | None]] = []
    for column in table.columns:
        stem, currency = _money_stem(column)
        label = headers.get(stem)
        if label is None:
            continue
        found.append((column, label, currency))
    return found


def _money_stem(column: CatalogColumn) -> tuple[str, str | None]:
    name = column.source_name.strip().lower()
    stem, separator, suffix = name.rpartition("_")
    if separator and suffix.upper() in _ISO:
        return stem, suffix.upper()
    return name, None


def _display_name(table: CatalogTable) -> str:
    return table.dataset_name.replace("_", " ")


def _attribution(table: CatalogTable) -> str:
    return (
        f"{table.dataset_name} version {table.version_number} "
        f"(dataset {table.dataset_id}, version id {table.version_id})"
    )


def _row_currency(row: Mapping[str, object], source: ExpenditureSource, scope: ExpenditureScope) -> str:
    if "currency_code" in row:
        raw = row.get("currency_code")
        text = "" if raw is None else str(raw).strip()
        return text.upper() if text else _NOT_RECORDED
    if len(scope.currencies) == 1 and source.currency_column is not None:
        return scope.currencies[0]
    if source.fixed_currency:
        return source.fixed_currency
    return _NOT_RECORDED


def _source_currency_label(source: ExpenditureSource) -> str:
    if source.fixed_currency:
        return source.fixed_currency
    return _NOT_RECORDED


def _period_label(row: Mapping[str, object]) -> str:
    period = row.get("period")
    if period is not None and str(period).strip():
        return str(period).strip()
    year = row.get("period_year")
    quarter = row.get("period_quarter")
    if year is not None and quarter is not None:
        year_text = str(year).strip()
        quarter_text = str(quarter).strip().upper()
        if quarter_text.startswith("Q"):
            return f"{year_text}-{quarter_text}"
        return f"{year_text} {quarter_text}".strip()
    if year is not None:
        return str(year).strip()
    return "unlabeled period"


def _currency_order(grouped: Mapping[str, object]) -> list[str]:
    recorded = sorted(code for code in grouped if code != _NOT_RECORDED)
    if _NOT_RECORDED in grouped:
        recorded.append(_NOT_RECORDED)
    return recorded


def _money_text(value: object) -> str | None:
    number = _number(value)
    if number is None:
        return None
    return format(number.quantize(Decimal("0.01")), "f")


def _intent(scope: ExpenditureScope) -> str:
    adjective = "Highest" if scope.direction == "max" else "Lowest"
    return (
        f"{adjective} {scope.grain} expenditure by source and currency. "
        "Figures come from validated grouped queries, not from a model."
    )


def _datasets_used(validated: ValidatedPlan) -> list[DatasetSourceRefView]:
    return [
        DatasetSourceRefView(
            dataset_id=table.dataset_id,
            dataset_name=table.dataset_name,
            version_id=table.version_id,
            version_number=table.version_number,
            table_id=table.id,
            table_name=table.name,
            filename=table.filename,
        )
        for table in validated.active_tables.values()
    ]


def _columns_used(validated: ValidatedPlan) -> list[ColumnRefView]:
    return [
        ColumnRefView(
            table_id=table.id,
            table_name=table.name,
            column_id=column.id,
            source_name=column.source_name,
            semantic_role=column.semantic_role,
            inferred_type=column.inferred_type,
            validation_status=column.validation_status,
        )
        for table, column in validated.referenced_columns
    ]


def _merge_exclusions(base: ExclusionSummaryView, result: ExecutionResult) -> ExclusionSummaryView:
    item = result.exclusions
    return ExclusionSummaryView(
        invalid_numeric=base.invalid_numeric + item.invalid_numeric,
        invalid_date=base.invalid_date + item.invalid_date,
        invalid_boolean=base.invalid_boolean + item.invalid_boolean,
        formula_cells=base.formula_cells + item.formula_cells,
        null_or_empty=base.null_or_empty + item.null_or_empty,
        missing_currency=base.missing_currency + item.missing_currency,
        ambiguous_currency=base.ambiguous_currency + item.ambiguous_currency,
        invalid_currency=base.invalid_currency + item.invalid_currency,
        conflicting_currency=base.conflicting_currency + item.conflicting_currency,
        total_excluded=base.total_excluded + item.total_invalid,
    )


def _status_views(catalog: WorkspaceCatalog) -> list[DatasetStatusView]:
    return [
        DatasetStatusView(
            dataset_id=entry.dataset_id,
            dataset_name=entry.dataset_name,
            availability=entry.availability,
            version_id=entry.version_id,
            version_number=entry.version_number,
            previous_version_id=entry.previous_version_id,
            filename=entry.filename,
            status=entry.status,
            error_detail=entry.error_detail,
            error_count=entry.error_count,
            warning_count=entry.warning_count,
            reason=entry.reason,
        )
        for entry in catalog.dataset_statuses
    ]


def _execution(started: float, timeout_ms: int, *, limit: int, truncated: bool, catalog: WorkspaceCatalog) -> ExecutionMetadataView:
    return ExecutionMetadataView(
        duration_ms=round((time.perf_counter() - started) * 1000, 2),
        read_only=True,
        statement_timeout_ms=timeout_ms,
        row_limit=limit,
        truncated=truncated,
        dataset_counts=catalog.status_counts(),
    )


def _clarification(
    question: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
    message: str,
    *,
    options: tuple[str, ...] = (),
) -> StructuredQueryResponse:
    return _finished_response(
        question=question,
        catalog=catalog,
        started=started,
        timeout_ms=timeout_ms,
        status="clarification_needed",
        answer=message,
        interpreted_intent="Expenditure sources could not be distinguished.",
        clarification=message,
        options=list(options),
    )


def _finished_response(
    *,
    question: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
    status: Literal["answered", "clarification_needed", "unsupported", "no_data"],
    answer: str,
    interpreted_intent: str,
    datasets: Sequence[DatasetSourceRefView] = (),
    columns: Sequence[ColumnRefView] = (),
    filters: Sequence[str] = (),
    warnings: Sequence[str] = (),
    exclusions: ExclusionSummaryView | None = None,
    rows: Sequence[Mapping[str, object]] | None = None,
    matched: int = 0,
    truncated: bool = False,
    deterministic: bool = False,
    clarification: str | None = None,
    options: list[str] | None = None,
) -> StructuredQueryResponse:
    winner_rows = [dict(row) for row in rows or ()]
    result_columns = [
        ResultColumnView(key="source", label="Source", data_type="string"),
        ResultColumnView(key="metric", label="Metric", data_type="string"),
        ResultColumnView(key="currency", label="Currency", data_type="string"),
        ResultColumnView(key="period", label="Period", data_type="string"),
        ResultColumnView(key="amount", label="Amount", data_type="decimal", is_aggregation=True),
        ResultColumnView(key="version", label="Version", data_type="string"),
        ResultColumnView(key="tie", label="Tie", data_type="string"),
    ]
    return StructuredQueryResponse(
        status=status,
        question=question,
        interpreted_intent=interpreted_intent,
        answer=answer,
        clarification_question=clarification,
        clarification_options=options or [],
        datasets_used=list(datasets),
        columns_used=list(columns),
        applied_filters=list(dict.fromkeys(filters)),
        columns=result_columns if winner_rows else [],
        rows=winner_rows,
        row_count=len(winner_rows),
        matched_record_count=matched,
        total_row_count=len(winner_rows),
        warnings=list(dict.fromkeys(warnings)),
        exclusions=exclusions or ExclusionSummaryView(),
        dataset_statuses=_status_views(catalog),
        execution=_execution(
            started,
            timeout_ms,
            limit=MAX_LIMIT,
            truncated=truncated,
            catalog=catalog,
        ),
        deterministic_extreme=deterministic,
    )
