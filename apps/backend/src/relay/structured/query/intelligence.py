"""Deterministic metric, date, and filter understanding for structured questions.

This layer decides what a business question is asking before a query plan is
executed. The model may still draft a plan for questions this layer does not
recognise. It does not write SQL, invent currencies, or turn a project-level
total into a quarterly expenditure series.
"""

from __future__ import annotations

import calendar
import time
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from relay.core.logging import get_logger
from relay.schemas.structured_query import (
    AggregationDetailView,
    ColumnRefView,
    ConversionProvenanceView,
    DatasetSourceRefView,
    DatasetStatusView,
    ExclusionSummaryView,
    ExecutionMetadataView,
    FinancialComparisonView,
    ResultColumnView,
    StructuredQueryResponse,
    ValuationOutcomeView,
)
from relay.structured.errors import StructuredError
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.comparison import (
    AmountPoint,
    Alignment,
    align_series,
    money,
    normalize_period,
    render_alignment,
)
from relay.structured.query.continuity import (
    FollowUpDelta,
    MemoryFilter,
    StructuredMemory,
    parse_follow_up,
)
from relay.structured.query.executor import (
    DEFAULT_STATEMENT_TIMEOUT_MS,
    ExecutionResult,
    QueryExecutionError,
    execute_validated_plan,
)
from relay.structured.query.expenditure import _DOCUMENT as _DOCUMENT_CUE
from relay.structured.query.extremes import _join_names, _number, resolve_grouped_extreme
from relay.structured.query.plan import (
    FX_CONVERSION_LIMIT,
    MAX_LIMIT,
    AggregationSpec,
    ColumnSelection,
    DateRangeFilter,
    FilterCondition,
    FilterGroup,
    StructuredQueryPlan,
    TableRef,
    TimeGrain,
)
from relay.structured.query.temporal import check_temporal_compatibility
from relay.structured.query.validate import PlanValidationError, ValidatedPlan, validate_plan
from relay.fx.codes import ISO_4217, normalize_currency
from relay.fx.convert import RateBook
from relay.fx.errors import FxError
from relay.structured.validate import CURRENCY_CODES

logger = get_logger(__name__)

MetricId = Literal[
    "transaction_expenditure",
    "operating_expenses",
    "project_expenditure",
    "department_budget",
    "invoice_total",
    "payment",
    "employee_count",
    "project_count",
    "attribute_count",
]
Action = Literal["answer", "clarify", "unsupported", "defer"]
AggregationMode = Literal["sum", "count", "rows", "max"]
ConversionMode = Literal["historical", "current"]
ReportingOrigin = Literal["user", "workspace_default"]

_FOLLOW_UP = "\nFollow-up:"
_CLARIFICATION = "\nUser clarification:"

_ACTUAL_HEADERS = {"actual_expenditure", "actual_spend", "actual_spending"}
_BUDGET_HEADERS = {
    "quarterly_allocation",
    "annual_approved_budget",
    "approved_budget",
    "budget_amount",
}
_OPERATING_HEADERS = {"operating_expenses", "operating_expenditure"}
_FORECAST_HEADERS = {"forecast_expenditure", "forecasted_expenditure", "forecast_spend"}
_EXPENDITURE_DATES = frozenset({"transaction_date", "expense_date"})
_ANNUAL_BUDGETS = frozenset({"annual_approved_budget", "approved_budget", "budget_amount"})

_OPERATING_CUE = re.compile(
    r"\boperating\s+(?:expenses|expense|expenditure|expenditures|costs)\b|\breported\s+operating\b",
    re.IGNORECASE,
)
_PROJECT_EXP_CUE = re.compile(
    r"\bproject\s+(?:expenditure|expenditures|spend(?:ing)?|spent|expenses|expense)\b"
    r"|\b(?:expenditure|expenditures|spend(?:ing)?|spent)\s+on\s+projects?\b",
    re.IGNORECASE,
)
_TRANSACTION_CUE = re.compile(
    r"\b(?:transaction(?:-level)?(?:\s+expenditure)?|actual\s+transaction|ledger)\b",
    re.IGNORECASE,
)
_BUDGET_CUE = re.compile(r"\bbudgets?\b", re.IGNORECASE)
_INVOICE_CUE = re.compile(r"\binvoices?\b", re.IGNORECASE)
_PAYMENT_CUE = re.compile(r"\bpayments?\b", re.IGNORECASE)
_PAID_INVOICE = re.compile(r"\bpaid\s+invoices?\b", re.IGNORECASE)
_JOINING = re.compile(r"\b(?:join(?:ing|ed)?|hired|hires)\b", re.IGNORECASE)
_EMPLOYEE_CUE = re.compile(
    r"\b(?:employee counts?|employees?\s+(?:joined|hired)|"
    r"how many (?:employees|people|staff)|headcount|joining counts?|"
    r"(?:do we|does the company) employ)\b",
    re.IGNORECASE,
)
_EXCEEDED = re.compile(r"\b(?:exceeded|over budget|under budget|budget variance)\b", re.IGNORECASE)
_ACTUALS = re.compile(r"\bactuals?\b", re.IGNORECASE)
_BEST = re.compile(r"\b(?:performed best|best performing)\b", re.IGNORECASE)
_PROJECT_COUNT_CUE = re.compile(
    r"\b(?:project counts?|number of projects|how many projects|count of projects)\b",
    re.IGNORECASE,
)
_SPEND_CUE = re.compile(r"\b(?:spend|spent|spending)\b", re.IGNORECASE)
_EXPENSE_WORD = re.compile(r"\bexpenses?\b", re.IGNORECASE)
_EXPENDITURE_WORD = re.compile(r"\bexpenditures?\b", re.IGNORECASE)
_COMPARE = re.compile(r"\b(?:compare|compared|comparison|versus|vs\.?)\b", re.IGNORECASE)
_CONVERT_TO = re.compile(
    r"\b(?:convert(?:ed)?|conversion)\s+(?:.{0,48}?)(?:to|into)\s+([A-Za-z]{3})\b",
    re.IGNORECASE,
)
_IN_CODE = re.compile(r"\b(?:in|into|to)\s+([A-Za-z]{3})\b", re.IGNORECASE)
_SOURCE_CCY = re.compile(
    r"\b(?:only|paid in|in currency|currency)\s+([A-Za-z]{3})\b|\b([A-Za-z]{3})\s+transactions?\b",
    re.IGNORECASE,
)
_TODAY_CUE = re.compile(r"\b(?:today|current(?:ly)?|now|latest|indicative)\b", re.IGNORECASE)
_EQUIV = re.compile(r"\bequivalent\b", re.IGNORECASE)
_AMOUNT_CCY = re.compile(r"([0-9][0-9,]*(?:\.[0-9]+)?)\s+([A-Za-z]{3})\b")
_SPOT = re.compile(
    r"(?:what(?:'s|\s+is)|convert|current equivalent of|valuation of)\s+"
    r"(?:(?:the\s+)?(?:current\s+)?equivalent of\s+)?"
    r"(?:(?P<pre>[A-Za-z]{3})\s+)?(?P<amount>[0-9][0-9,]*(?:\.[0-9]+)?)\s*(?P<post>[A-Za-z]{3})?"
    r"\s+(?:in|to|into)\s+(?P<target>[A-Za-z]{3})",
    re.IGNORECASE,
)
_FINANCIAL_METRICS = frozenset(
    {
        "transaction_expenditure",
        "operating_expenses",
        "project_expenditure",
        "department_budget",
        "invoice_total",
        "payment",
    }
)
_ACTUAL_WORD = re.compile(r"\bactual\b", re.IGNORECASE)
_TOTAL_WORD = re.compile(r"\b(?:what was|what were|how much|how many|total|sum|average)\b", re.IGNORECASE)
_SHOW_WORD = re.compile(r"\b(?:show|list|find)\b", re.IGNORECASE)
_HIGH = re.compile(r"\b(?:highest|maximum|most|largest|greatest|top)\b", re.IGNORECASE)
_LOW = re.compile(r"\b(?:lowest|minimum|least|smallest)\b", re.IGNORECASE)
_QUARTER_TOKEN = re.compile(r"\bq([1-4])\b", re.IGNORECASE)
_LAST_QUARTER = re.compile(r"\blast\s+quarter\b", re.IGNORECASE)
_AMOUNT = re.compile(
    r"\b(at least|no less than|at most|no more than|greater than or equal to|less than or equal to|"
    r"greater than|more than|less than|above|over|below|under)\s+([0-9][0-9,]*(?:\.[0-9]+)?)",
    re.IGNORECASE,
)
_EXCLUDE = re.compile(
    r"\b(?:excluding|except|without|other than)\s+([A-Za-z][A-Za-z&]*(?:\s+[A-Za-z][A-Za-z&]*)?)",
    re.IGNORECASE,
)
_VENDOR_VALUE = re.compile(
    r"\bvendors?\s+(?!had\b|have\b|with\b|received\b|was\b|were\b)([A-Za-z0-9][\w.&'-]*)",
    re.IGNORECASE,
)
_DEPT_BEFORE_METRIC = re.compile(
    r"\b([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)?)\s+"
    r"(?:expenditure|expenditures|expenses|expense|spend|spending|budget|budgets|invoices|invoice)\b"
)
_FOR_VALUE = re.compile(r"\bfor\s+([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)?)\b")
_RANGE = re.compile(r"\bfrom\s+((?:19|20)\d{2})\s+(?:to|through)\s+((?:19|20)\d{2})\b", re.IGNORECASE)
_NOT_DEPARTMENT = frozenset(
    {
        "show",
        "what",
        "which",
        "who",
        "must",
        "should",
        "is",
        "are",
        "was",
        "were",
        "a",
        "an",
        "do",
        "does",
        "did",
        "we",
        "you",
        "how",
        "many",
        "much",
        "there",
        "total",
        "our",
        "the",
        "transaction",
        "actual",
        "reported",
        "operating",
        "project",
        "quarterly",
        "annual",
        "approved",
        "allocation",
        "highest",
        "lowest",
        "exceeded",
        "their",
        "over",
        "under",
        "paid",
        "invoice",
        "invoices",
        "compare",
        "department",
        "vendor",
        "vendors",
        "region",
        "country",
        "office",
        "city",
        "financial",
        "reporting",
        "statutory",
        "company",
        "organisation",
        "organization",
        "workforce",
        "total",
        "all",
        "every",
        "last",
        "next",
        "current",
        "previous",
        "calendar",
        "whole",
        "entire",
        "year",
        "month",
        "quarter",
        "week",
        "today",
    }
)
_UNSUPPORTED_DIMENSION = re.compile(
    r"\b(?:by|for)\s+(region|country|office|city)\s+([A-Za-z0-9][\w-]*)",
    re.IGNORECASE,
)
_AMOUNT_OPS = {
    "above": "gt",
    "over": "gt",
    "greater than": "gt",
    "more than": "gt",
    "at least": "gte",
    "no less than": "gte",
    "greater than or equal to": "gte",
    "below": "lt",
    "under": "lt",
    "less than": "lt",
    "at most": "lte",
    "no more than": "lte",
    "less than or equal to": "lte",
}
_CHOICES = {
    "transaction-level expenditure": "transaction_expenditure",
    "transaction expenditure": "transaction_expenditure",
    "reported operating expenses": "operating_expenses",
    "operating expenses": "operating_expenses",
    "project expenditure": "project_expenditure",
    "show total project expenditure": "project_total",
    "quarterly allocation": "budget_quarterly",
    "annual approved budget": "budget_annual",
}

ExecutePlan = Callable[[Session, UUID, ValidatedPlan], ExecutionResult]


@dataclass(frozen=True)
class MetricBinding:
    metric_id: MetricId
    label: str
    table: CatalogTable
    measure: CatalogColumn | None
    date_column: CatalogColumn | None
    period_year: CatalogColumn | None
    period_quarter: CatalogColumn | None
    currency_column: CatalogColumn | None
    fixed_currency: str | None
    measure_stem: str | None = None
    fixed_currency_origin: str | None = None

    @property
    def dataset_label(self) -> str:
        return self.table.dataset_name.replace("_", " ")


@dataclass(frozen=True)
class ParsedFilter:
    kind: str
    operator: str
    value: str
    column: CatalogColumn | None
    unresolved: str | None = None

    @property
    def resolved(self) -> bool:
        return self.column is not None and not self.unresolved


@dataclass(frozen=True)
class QuestionUnderstanding:
    action: Action
    metric_id: MetricId | None = None
    metric_label: str | None = None
    bindings: tuple[MetricBinding, ...] = ()
    secondary: tuple[MetricBinding, ...] = ()
    grain: TimeGrain | None = None
    period_start: date | None = None
    period_end: date | None = None
    period_label: str | None = None
    filters: tuple[ParsedFilter, ...] = ()
    group_by: tuple[str, ...] = ()
    aggregation: AggregationMode = "sum"
    extreme: Literal["max", "min"] | None = None
    per_period: bool = False
    distinct_column: CatalogColumn | None = None
    message: str | None = None
    options: tuple[str, ...] = ()
    comparison: bool = False
    budget_stem: str | None = None
    asks_exceeded: bool = False
    reporting_currency: str | None = None
    conversion_mode: ConversionMode | None = None
    reporting_origin: ReportingOrigin | None = None
    spot_amount: Decimal | None = None
    spot_source_currency: str | None = None
    valuation_purpose: str | None = None
    result_limit: int | None = None
    focus_quarter: int | None = None
    explain: bool = False

    @property
    def primary(self) -> MetricBinding | None:
        return self.bindings[0] if len(self.bindings) == 1 else None


@dataclass(frozen=True)
class MetricIndex:
    by_metric: dict[MetricId, tuple[MetricBinding, ...]]


def _attribute_understanding(
    question: str,
    catalog: WorkspaceCatalog,
    choice: str | None,
) -> QuestionUnderstanding | None:
    """Keep a distinct-attribute count on the column the question named."""

    from relay.structured.query.attributes import resolve_attribute_count

    resolved = resolve_attribute_count(question, catalog, choice)
    if resolved is None:
        return None
    if resolved.action == "clarify" or resolved.table is None:
        return QuestionUnderstanding(
            action="clarify",
            metric_id="attribute_count",
            metric_label=f"distinct {resolved.column_name}",
            message=resolved.message,
            options=resolved.options,
            distinct_column=resolved.column,
        )
    table = resolved.table
    binding = MetricBinding(
        "attribute_count",
        f"distinct {resolved.column_name}",
        table,
        resolved.column,
        None,
        None,
        None,
        None,
        None,
    )
    return QuestionUnderstanding(
        action="answer",
        metric_id="attribute_count",
        metric_label=f"distinct {resolved.column_name}",
        bindings=(binding,),
        aggregation="count",
        distinct_column=resolved.column,
    )


def _identity_column(table: CatalogTable) -> CatalogColumn | None:
    """Person key used for a headcount. A name or email is not that key."""

    for column in table.columns:
        folded = re.sub(r"[^a-z0-9]", "", column.source_name.lower())
        if folded in {"employeeid", "employeeref", "staffid", "personid"}:
            return column
    return None


def mentions_source_document(question: str) -> bool:
    """True when the question also asks about uploaded documents."""

    return _DOCUMENT_CUE.search(question or "") is not None


def structured_route_hint(question: str, catalog: WorkspaceCatalog) -> str | None:
    """Short intent when this question should skip the capability router."""

    if mentions_source_document(question) or _FOLLOW_UP in question:
        return None
    understanding = understand_question(question, catalog)
    if understanding.action != "defer":
        return understanding.metric_label or "Structured business data"
    from relay.structured.relationships.business import route_label

    return route_label(question)


def understand_question(
    question: str,
    catalog: WorkspaceCatalog,
    *,
    today: date | None = None,
    memory: StructuredMemory | None = None,
    headcount_dataset_id: UUID | None = None,
    headcount_unavailable_reason: str | None = None,
    reporting_currency_code: str | None = None,
) -> QuestionUnderstanding:
    """Classify a question against the workspace catalog. This does not query rows."""

    text = question.strip()
    current_day = today or date.today()
    if not text:
        return QuestionUnderstanding(action="defer")
    if _FOLLOW_UP in text:
        follow = text.split(_FOLLOW_UP, 1)[1].strip()
        if mentions_source_document(follow):
            return QuestionUnderstanding(action="defer")
        if memory is not None:
            return continue_from_memory(
                memory,
                follow,
                catalog,
                today=current_day,
                headcount_dataset_id=headcount_dataset_id,
                headcount_unavailable_reason=headcount_unavailable_reason,
                reporting_currency_code=reporting_currency_code,
            )
        # A complete latest question can be answered on its own. An elliptical
        # follow-up still defers when no previous metric was carried forward.
        if follow:
            return understand_question(
                follow,
                catalog,
                today=current_day,
                headcount_dataset_id=headcount_dataset_id,
                headcount_unavailable_reason=headcount_unavailable_reason,
                reporting_currency_code=reporting_currency_code,
            )
        return QuestionUnderstanding(action="defer")
    if mentions_source_document(text):
        return QuestionUnderstanding(action="defer")
    spot = _spot_conversion(text)
    if spot is not None:
        return _stamp_purpose(spot, text)
    original, choice = _split_choice(text)
    counted = _attribute_understanding(original, catalog, choice)
    if counted is not None:
        return _stamp_purpose(counted, original)
    index = discover_metrics(catalog)
    parsed = _parse_shape(original, index, today=current_day)
    if choice:
        parsed = _apply_choice(parsed, choice, index)
    decided = _decide(
        original if not choice else original,
        parsed,
        index,
        choice,
        headcount_dataset_id=headcount_dataset_id,
        headcount_unavailable_reason=headcount_unavailable_reason,
    )
    return _stamp_purpose(
        _apply_reporting(decided, parsed, reporting_currency_code, original if not choice else original),
        original if not choice else original,
    )


def try_answer_with_intelligence(
    session: Session,
    workspace_id: UUID,
    question: str,
    catalog: WorkspaceCatalog,
    *,
    started: float,
    timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
    execute: ExecutePlan | None = None,
    today: date | None = None,
    memory: StructuredMemory | None = None,
    headcount_dataset_id: UUID | None = None,
    headcount_unavailable_reason: str | None = None,
    reporting_currency_code: str | None = None,
    rates: RateBook | None = None,
) -> StructuredQueryResponse | None:
    """Answer, clarify, or abstain. Return None when the planner should run."""

    understanding = understand_question(
        question,
        catalog,
        today=today,
        memory=memory,
        headcount_dataset_id=headcount_dataset_id,
        headcount_unavailable_reason=headcount_unavailable_reason,
        reporting_currency_code=reporting_currency_code,
    )
    from relay.fx.valuation import PRIVILEGED_PURPOSES, detect_explicit_purpose, gate_purpose

    explicit = detect_explicit_purpose(question)
    if explicit in PRIVILEGED_PURPOSES:
        policy = _policy_for(session, workspace_id)
        blocked = gate_purpose(explicit, policy, mode=understanding.conversion_mode or "historical")
        if blocked is not None:
            from relay.structured.query.fx_answer import valuation_from_decision

            return _message_response(
                question,
                catalog,
                started,
                timeout_ms,
                status="unsupported",
                message=blocked.message,
                intent=understanding.metric_label or explicit,
                valuation=valuation_from_decision(blocked),
            )
        understanding = replace(understanding, valuation_purpose=explicit)
    if understanding.action == "defer":
        return None
    logger.info(
        "structured_query_intent action=%s metric=%s grain=%s filters=%s comparison=%s",
        understanding.action,
        understanding.metric_id,
        understanding.grain,
        len(understanding.filters),
        understanding.comparison,
    )
    if understanding.action == "clarify":
        return _message_response(
            question,
            catalog,
            started,
            timeout_ms,
            status="clarification_needed",
            message=understanding.message or "A more specific metric is needed.",
            intent=understanding.metric_label or "The metric is ambiguous.",
            options=understanding.options,
        )
    if understanding.action == "unsupported":
        return _message_response(
            question,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=understanding.message or "The available datasets cannot answer that question.",
            intent=understanding.metric_label or "Unsupported analysis",
        )
    policy = _policy_for(session, workspace_id)
    if understanding.action == "answer" and (
        understanding.valuation_purpose is not None or understanding.reporting_currency
    ):
        from relay.fx.valuation import gate_purpose

        purpose = understanding.valuation_purpose or policy.default_purpose
        understanding = replace(understanding, valuation_purpose=purpose)
        blocked = gate_purpose(purpose, policy, mode=understanding.conversion_mode or "historical")
        if blocked is not None:
            from relay.structured.query.fx_answer import valuation_from_decision

            return _message_response(
                question,
                catalog,
                started,
                timeout_ms,
                status="unsupported",
                message=blocked.message,
                intent=understanding.metric_label,
                valuation=valuation_from_decision(blocked),
            )
    runner = execute or execute_validated_plan
    if understanding.spot_amount is not None and understanding.spot_source_currency and understanding.reporting_currency:
        return _answer_spot(
            question, catalog, understanding, started, timeout_ms, session, workspace_id, rates, today
        )
    try:
        if understanding.comparison:
            response = _answer_comparison(
                session,
                workspace_id,
                question,
                catalog,
                understanding,
                runner,
                started,
                timeout_ms,
                rates=rates,
                today=today,
            )
        else:
            response = _answer_single(
                session,
                workspace_id,
                question,
                catalog,
                understanding,
                runner,
                started,
                timeout_ms,
                rates=rates,
                today=today,
            )
        return _ensure_continuity(response, understanding)
    except PlanValidationError as exc:
        logger.info("structured_query_intent plan rejected code=%s", exc.code)
        return None
    except QueryExecutionError as exc:
        if exc.clarification:
            return _message_response(
                question,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed",
                message=exc.message,
                intent=understanding.metric_label,
                options=exc.options,
            )
        raise StructuredError(exc.code, exc.message, status_code=exc.status_code) from exc


def discover_metrics(catalog: WorkspaceCatalog) -> MetricIndex:
    """Find metric bindings that the catalog can actually support."""

    found: dict[MetricId, list[MetricBinding]] = {
        "transaction_expenditure": [],
        "operating_expenses": [],
        "project_expenditure": [],
        "department_budget": [],
        "invoice_total": [],
        "payment": [],
        "employee_count": [],
        "project_count": [],
    }
    for table in catalog.tables:
        for binding in _bindings_for_table(table):
            found[binding.metric_id].append(binding)
    return MetricIndex(by_metric={key: tuple(value) for key, value in found.items()})


def policy_question(metric_id: str, grain: TimeGrain | None, *, period: bool = False) -> str:
    """A single-metric question used only to apply the existing date policy.

    An untimed total must not be given a year or quarter, or the date policy
    will demand a date column the user did not ask to group by.
    """

    labels = {
        "transaction_expenditure": "transaction expenditure",
        "operating_expenses": "operating expenses",
        "project_expenditure": "project expenditure",
        "invoice_total": "invoice totals",
        "payment": "payments",
        "project_count": "project counts",
        "employee_count": "employee counts joined",
        "department_budget": "department budget",
    }
    label = labels.get(metric_id, "metric")
    if grain:
        return f"{label} by {grain}"
    if period:
        return f"{label} in 2025"
    return f"{label} total"


@dataclass
class _Shape:
    metric_id: MetricId | None = None
    comparison: bool = False
    secondary_id: MetricId | None = None
    grain: TimeGrain | None = None
    period_start: date | None = None
    period_end: date | None = None
    period_label: str | None = None
    filters: list[ParsedFilter] | None = None
    group_by: tuple[str, ...] = ()
    aggregation: AggregationMode = "sum"
    extreme: Literal["max", "min"] | None = None
    per_period: bool = False
    budget_stem: str | None = None
    time_requested: bool = False
    ambiguous_years: tuple[str, ...] = ()
    named_choice: str | None = None
    preferred_role: str | None = None
    asks_exceeded: bool = False
    reporting_currency: str | None = None
    conversion_mode: ConversionMode | None = None
    reporting_origin: ReportingOrigin | None = None
    spot_amount: Decimal | None = None
    spot_source_currency: str | None = None
    focus_quarter: int | None = None
    explain: bool = False


def _decide(
    question: str,
    shape: _Shape,
    index: MetricIndex,
    choice: str | None,
    *,
    headcount_dataset_id: UUID | None = None,
    headcount_unavailable_reason: str | None = None,
) -> QuestionUnderstanding:
    if _BEST.search(question) and shape.metric_id is None and not shape.comparison:
        return _clarify(
            "Which measure should I use to decide which department performed best?",
            options=("Transaction expenditure", "Approved budget", "Operating expenses"),
        )
    if shape.ambiguous_years:
        years = " or ".join(shape.ambiguous_years)
        return _clarify(f"Which year should I use, {years}?", options=shape.ambiguous_years)
    if shape.named_choice == "needs_year":
        return _clarify("Which year should that quarter refer to?")
    if shape.comparison:
        return _decide_comparison(shape, index)
    if shape.metric_id is None:
        return QuestionUnderstanding(action="defer")
    metric_id = shape.metric_id
    if shape.named_choice == "ambiguous_spend":
        ambiguous = _ambiguous_spend(index, shape)
        if ambiguous is not None:
            return ambiguous
    scope = f"{question} {choice}" if choice else question
    bindings = _limit_named(scope, index.by_metric.get(metric_id, ()))
    if metric_id == "employee_count":
        named = _named_bindings(scope, index.by_metric.get(metric_id, ()))
        if not named:
            if headcount_unavailable_reason:
                return _clarify(headcount_unavailable_reason, metric_id=metric_id)
            if headcount_dataset_id is not None:
                configured = tuple(
                    item for item in bindings if item.table.dataset_id == headcount_dataset_id
                )
                if not configured:
                    return _clarify(
                        "The configured authoritative headcount source is not queryable. "
                        "Choose a new headcount source in Data Explorer settings; "
                        "no other employee dataset was substituted.",
                        metric_id=metric_id,
                    )
                bindings = configured
            else:
                bindings = _employee_population(question, bindings)
    if metric_id == "department_budget":
        return _decide_budget(question, shape, bindings)
    if len(bindings) > 1:
        names = tuple(dict.fromkeys(item.dataset_label for item in bindings))
        if metric_id == "employee_count" and headcount_dataset_id is None and not headcount_unavailable_reason:
            message = (
                "More than one employee dataset can answer this, and no authoritative headcount source is configured. "
                "An administrator can set one in Data Explorer under Authoritative headcount source. "
                "The employee directory and any planning baseline are not chosen automatically."
            )
        else:
            message = f"More than one dataset can answer {_label(metric_id)}. Which one should I use?"
        return _clarify(message, options=names, metric_id=metric_id)
    if not bindings:
        return _missing_metric(metric_id, shape, index)
    binding = bindings[0]
    if shape.preferred_role and binding.date_column is None:
        match = _role_columns(binding.table, frozenset({shape.preferred_role}))
        if len(match) == 1:
            binding = replace(binding, date_column=match[0])
    date_choice = _date_choice(binding, shape)
    if date_choice is not None:
        return date_choice
    conflict = _named_date_conflict(question, binding)
    if conflict is not None:
        return conflict
    filters = _attach_filters(shape, binding)
    blocked = _unresolved(filters)
    if blocked is not None:
        return blocked
    temporal = _temporal_block(shape, binding)
    if temporal is not None:
        return temporal
    if metric_id == "employee_count" and binding.date_column is None and (
        shape.grain is not None
        or shape.period_start is not None
        or shape.time_requested
        or _JOINING.search(question) is not None
    ):
        return _unsupported(
            "Employee joining counts need a hire or joining date, and the available employee data does not include one.",
            metric_id="employee_count",
        )
    aggregation = shape.aggregation
    if metric_id in {"employee_count", "project_count"}:
        if binding.measure_stem == "stored_headcount":
            aggregation = "max" if shape.extreme and not shape.group_by else "sum"
        else:
            aggregation = "count"
    elif shape.aggregation == "rows":
        aggregation = "rows"
    if "project" in shape.group_by and _project_column(binding.table) is None:
        return _unsupported(
            f"The {binding.dataset_label} has no project identifier, and there is no approved join to a project register. "
            "I can't group these records by project.",
            metric_id=metric_id,
        )
    return QuestionUnderstanding(
        action="answer",
        metric_id=metric_id,
        metric_label=_label(metric_id),
        bindings=(binding,),
        grain=shape.grain,
        period_start=shape.period_start,
        period_end=shape.period_end,
        period_label=shape.period_label,
        filters=tuple(filters),
        group_by=shape.group_by,
        aggregation=aggregation,
        extreme=shape.extreme,
        per_period=shape.per_period,
        comparison=False,
        budget_stem=binding.measure_stem,
        asks_exceeded=shape.asks_exceeded,
        result_limit=getattr(shape, "result_limit", None),
        focus_quarter=shape.focus_quarter,
        explain=shape.explain,
    )


def _decide_comparison(shape: _Shape, index: MetricIndex) -> QuestionUnderstanding:
    left_id = shape.metric_id
    right_id = shape.secondary_id
    if left_id is None or right_id is None:
        return QuestionUnderstanding(action="defer")
    if left_id == "department_budget":
        budgets = index.by_metric.get("department_budget", ())
        sample = next(iter(budgets), None)
        if (
            shape.reporting_currency
            and sample is not None
            and sample.currency_column is None
            and not sample.fixed_currency
        ):
            return _clarify(
                f"The {sample.dataset_label} does not record a currency, so I can't convert the budget to "
                f"{shape.reporting_currency} or calculate a variance. I won't assume one.",
                metric_id="department_budget",
            )
        stems = {item.measure_stem for item in budgets}
        if "quarterly_allocation" in stems and stems & _ANNUAL_BUDGETS and shape.budget_stem is None:
            return _clarify(
                "Department budgets include both an annual approved budget and a quarterly allocation. "
                "Which one should I compare with actual expenditure?",
                options=("Quarterly allocation", "Annual approved budget"),
                metric_id="department_budget",
            )
    left = _prefer(index.by_metric.get(left_id, ()), shape.budget_stem)
    right = index.by_metric.get(right_id, ())
    if not left or not right:
        missing = _label(left_id if not left else right_id)
        return _unsupported(
            f"I can't compare those figures because {missing} is not available in the current datasets.",
            metric_id=left_id,
        )
    aggregation: AggregationMode = "max" if left[0].measure_stem in _ANNUAL_BUDGETS else "sum"
    if len(left) != 1 or len(right) != 1:
        return _clarify(
            "More than one dataset could be used in this comparison. Which source should I use?",
            options=tuple(dict.fromkeys(item.dataset_label for item in (*left, *right))),
        )
    return QuestionUnderstanding(
        action="answer",
        metric_id=left_id,
        metric_label=f"{_label(left_id)} compared with {_label(right_id)}",
        bindings=left,
        secondary=right,
        grain=shape.grain,
        period_start=shape.period_start,
        period_end=shape.period_end,
        period_label=shape.period_label,
        filters=_attach_filters(shape, left[0]),
        group_by=shape.group_by or (("department",) if left_id == "department_budget" else ()),
        aggregation=aggregation,
        comparison=True,
        budget_stem=left[0].measure_stem,
        asks_exceeded=shape.asks_exceeded,
    )


def _decide_budget(
    question: str,
    shape: _Shape,
    bindings: tuple[MetricBinding, ...],
) -> QuestionUnderstanding:
    if not bindings:
        return _unsupported(
            "No department budget is available in the current datasets.",
            metric_id="department_budget",
        )
    stems = {item.measure_stem for item in bindings}
    chosen = shape.budget_stem
    if chosen is None and "quarterly_allocation" in stems and stems & _ANNUAL_BUDGETS:
        return _clarify(
            "Department budgets include both an annual approved budget and a quarterly allocation. "
            "Which budget should I use?",
            options=("Quarterly allocation", "Annual approved budget"),
            metric_id="department_budget",
        )
    pool = bindings
    if chosen:
        pool = tuple(item for item in bindings if item.measure_stem == chosen)
    named = _limit_named(question, pool)
    if len(named) != 1:
        labels = tuple(dict.fromkeys(item.dataset_label for item in named or pool))
        if len(labels) > 1:
            return _clarify("Which budget dataset should I use?", options=labels, metric_id="department_budget")
        if not named:
            return _unsupported("That budget measure is not in the current datasets.", metric_id="department_budget")
    binding = named[0]
    filters = _attach_filters(shape, binding)
    blocked = _unresolved(filters)
    if blocked is not None:
        return blocked
    aggregation: AggregationMode = "max" if binding.measure_stem in _ANNUAL_BUDGETS else "sum"
    group = shape.group_by
    grain = shape.grain
    if binding.measure_stem == "quarterly_allocation" and not group and grain is None and shape.extreme is None:
        if binding.period_year is not None and binding.period_quarter is not None:
            group = ("period",)
            grain = "quarter"
    return QuestionUnderstanding(
        action="answer",
        metric_id="department_budget",
        metric_label="department budget",
        bindings=(binding,),
        grain=grain,
        period_start=shape.period_start,
        period_end=shape.period_end,
        period_label=shape.period_label,
        filters=tuple(filters),
        group_by=group,
        aggregation=aggregation,
        extreme=shape.extreme,
        budget_stem=binding.measure_stem,
    )


def _missing_metric(metric_id: MetricId, shape: _Shape, index: MetricIndex) -> QuestionUnderstanding:
    if metric_id == "transaction_expenditure":
        if shape.time_requested:
            if index.by_metric["operating_expenses"]:
                return _clarify(
                    "I can't break down transaction expenditure by period because no transaction date is available. "
                    "Reported operating expenses are a different metric. I can show those instead.",
                    options=("Reported operating expenses",),
                    metric_id="transaction_expenditure",
                )
            return _unsupported(
                "No transaction date is available for expenditure. "
                "A project start date, invoice date, or upload timestamp cannot be substituted.",
                metric_id="transaction_expenditure",
            )
        return QuestionUnderstanding(action="defer")
    if metric_id == "project_expenditure" and shape.time_requested:
        return _unsupported(
            "Project expenditure by period needs an expenditure date, and the current datasets do not have one. "
            "A project start date cannot be used instead.",
            metric_id="project_expenditure",
        )
    explanations = {
        "operating_expenses": "Reported operating expenses are not in the current datasets.",
        "project_expenditure": "Project expenditure totals are not in the current datasets.",
        "invoice_total": "Invoice totals need an invoice date, and that date is not available. A payment date was not used instead.",
        "payment": "No payment date is available. An invoice date is not a payment date.",
        "employee_count": "Employee joining counts need a hire or joining date, and the available employee data does not include one.",
        "project_count": "Project counts need a project start or end date, and that date is not available.",
        "department_budget": "No department budget is available in the current datasets.",
    }
    return _unsupported(explanations.get(metric_id, "That metric is not available."), metric_id=metric_id)


def _temporal_block(shape: _Shape, binding: MetricBinding) -> QuestionUnderstanding | None:
    if binding.metric_id != "project_expenditure":
        return None
    if shape.grain is None and shape.period_start is None and not shape.time_requested:
        return None
    if binding.date_column is not None:
        return None
    grain = shape.grain or "quarter"
    adjective = {"day": "daily", "month": "monthly", "quarter": "quarterly", "year": "yearly"}[grain]
    return _clarify(
        f"The {binding.dataset_label} contains project-level expenditure totals, but it does not provide "
        f"a compatible expenditure date for {adjective} breakdowns. I can show total project expenditure instead.",
        options=("Show total project expenditure",),
        metric_id="project_expenditure",
    )


def _named_date_conflict(question: str, binding: MetricBinding) -> QuestionUnderstanding | None:
    text = question.lower()
    if binding.metric_id == "invoice_total" and "payment date" in text:
        return _unsupported(
            "Invoice totals use the invoice date. A payment date was not used instead.",
            metric_id="invoice_total",
        )
    if binding.metric_id == "payment" and "invoice date" in text:
        return _unsupported(
            "Payments use the payment date. An invoice date was not used instead.",
            metric_id="payment",
        )
    return None


def _date_choice(binding: MetricBinding, shape: _Shape) -> QuestionUnderstanding | None:
    if shape.grain is None and shape.period_start is None and not shape.time_requested:
        return None
    if binding.date_column is not None:
        return None
    dates = _role_columns(binding.table, _EXPENDITURE_DATES if binding.metric_id == "transaction_expenditure" else frozenset())
    if binding.metric_id == "transaction_expenditure" and len(dates) > 1:
        return _clarify(
            "Should I group this by expense date or transaction date?",
            options=("Expense date", "Transaction date"),
            metric_id=binding.metric_id,
        )
    return None


def _ambiguous_spend(index: MetricIndex, shape: _Shape) -> QuestionUnderstanding | None:
    options: list[str] = []
    if _period_capable(index.by_metric["transaction_expenditure"], shape):
        options.append("Transaction-level expenditure")
    if _period_capable(index.by_metric["operating_expenses"], shape):
        options.append("Reported operating expenses")
    if _period_capable(index.by_metric["project_expenditure"], shape):
        options.append("Project expenditure")
    if len(options) < 2:
        return None
    if options == ["Transaction-level expenditure", "Reported operating expenses"]:
        message = "Do you mean transaction-level expenditure or reported operating expenses?"
    else:
        listed = ", ".join(option[0].lower() + option[1:] for option in options)
        message = f"Do you mean {listed}?"
    return replace(_clarify(message, options=tuple(options)), metric_label="expenditure")


def _parse_shape(question: str, index: MetricIndex, *, today: date) -> _Shape:
    shape = _Shape(filters=[])
    shape.grain = _grain(question)
    shape.per_period = bool(re.search(r"\b(?:each|per)\s+(?:quarter|month|year)\b", question, re.IGNORECASE))
    if _HIGH.search(question) and not _LOW.search(question):
        shape.extreme = "max"
    elif _LOW.search(question) and not _HIGH.search(question):
        shape.extreme = "min"
    _apply_period(question, shape, today)
    if shape.focus_quarter and shape.grain is None:
        shape.grain = "quarter"
    shape.time_requested = bool(
        shape.grain or shape.period_start or shape.period_label or _year_or_grain_words(question)
    )
    shape.group_by = _groups(question)
    _apply_reporting_shape(question, shape)
    shape.filters = _filters(question, index, reporting_currency=shape.reporting_currency)
    shape.aggregation = _aggregation(question, shape)
    _choose_metric(question, shape, index)
    return shape


def _spot_conversion(question: str) -> QuestionUnderstanding | None:
    if _EXPENDITURE_WORD.search(question) or _BUDGET_CUE.search(question) or _OPERATING_CUE.search(question):
        return None
    if _INVOICE_CUE.search(question) or _PAYMENT_CUE.search(question) or _EMPLOYEE_CUE.search(question):
        return None
    match = _SPOT.search(question)
    if match is None:
        return None
    amount = Decimal(match.group("amount").replace(",", ""))
    source = normalize_currency(match.group("pre") or match.group("post") or "")
    target = normalize_currency(match.group("target") or "")
    if source not in ISO_4217 or target not in ISO_4217:
        return _clarify("Name the source and target as ISO 4217 currency codes.")
    if source == target:
        return QuestionUnderstanding(
            action="answer",
            reporting_currency=target,
            conversion_mode="current",
            reporting_origin="user",
            spot_amount=amount,
            spot_source_currency=source,
            metric_label="current reference-rate equivalent",
        )
    return QuestionUnderstanding(
        action="answer",
        reporting_currency=target,
        conversion_mode="current",
        reporting_origin="user",
        spot_amount=amount,
        spot_source_currency=source,
        metric_label="current reference-rate equivalent",
    )


def _apply_reporting_shape(question: str, shape: _Shape) -> None:
    converted = _CONVERT_TO.search(question)
    if converted:
        code = normalize_currency(converted.group(1))
        if code in ISO_4217:
            shape.reporting_currency = code
            shape.reporting_origin = "user"
    elif not _SOURCE_CCY.search(question):
        in_code = _IN_CODE.search(question)
        if in_code:
            code = normalize_currency(in_code.group(1))
            if code in ISO_4217 and not _AMOUNT_CCY.search(question):
                shape.reporting_currency = code
                shape.reporting_origin = "user"
    if shape.reporting_currency is None:
        return
    if _TODAY_CUE.search(question) or _EQUIV.search(question):
        if shape.period_start is not None or shape.grain is not None:
            shape.conversion_mode = None
            shape.named_choice = "mixed_fx_modes"
        else:
            shape.conversion_mode = "current"
    else:
        shape.conversion_mode = "historical"


def _apply_reporting(
    result: QuestionUnderstanding,
    shape: _Shape,
    default_code: str | None,
    question: str,
) -> QuestionUnderstanding:
    if result.action != "answer" or result.spot_amount is not None:
        return result
    if shape.named_choice == "mixed_fx_modes":
        return _clarify(
            "Should I convert each amount on its historical date, or convert using the latest reference rate? "
            "I won't mix those methods in one total.",
            options=("Historical conversion", "Current reference rate"),
            metric_id=result.metric_id,
        )
    reporting = shape.reporting_currency
    origin: ReportingOrigin | None = shape.reporting_origin
    mode = shape.conversion_mode
    binding = result.primary
    if reporting is None and default_code and result.metric_id in _FINANCIAL_METRICS and not result.comparison:
        if binding is not None and (
            binding.currency_column is not None
            or (binding.fixed_currency is not None and binding.fixed_currency != default_code)
        ):
            reporting = normalize_currency(default_code)
            origin = "workspace_default"
            mode = "historical"
    if reporting is None:
        return result
    if reporting not in ISO_4217:
        return _clarify("That reporting currency is not a recognised ISO 4217 code.")
    if result.comparison:
        left = result.bindings[0] if result.bindings else None
        if left is not None and left.metric_id == "department_budget" and not left.fixed_currency and left.currency_column is None:
            return _clarify(
                f"The {left.dataset_label} does not record a currency, so I can't convert the budget to {reporting} "
                "or calculate a variance. I won't assume one.",
                metric_id=result.metric_id,
            )
    if binding is not None and binding.currency_column is None and binding.fixed_currency is None and result.metric_id in _FINANCIAL_METRICS:
        return _clarify(
            f"The {binding.dataset_label} does not record a currency, so I can't convert this answer to {reporting}. "
            "I won't assume one.",
            metric_id=result.metric_id,
        )
    if (
        binding is not None
        and binding.fixed_currency == reporting
        and binding.currency_column is None
        and origin == "workspace_default"
    ):
        return result
    return replace(
        result,
        reporting_currency=reporting,
        conversion_mode=mode or "historical",
        reporting_origin=origin or "user",
    )


def _choose_metric(question: str, shape: _Shape, index: MetricIndex) -> None:
    if _COMPARE.search(question):
        operating = bool(_OPERATING_CUE.search(question))
        budget = bool(_BUDGET_CUE.search(question))
        transaction = bool(
            _TRANSACTION_CUE.search(question)
            or _EXPENDITURE_WORD.search(question)
            or _SPEND_CUE.search(question)
            or _ACTUAL_WORD.search(question)
        )
        if operating and transaction:
            shape.comparison = True
            shape.metric_id = "operating_expenses"
            shape.secondary_id = "transaction_expenditure"
            return
        if budget and (transaction or _EXCEEDED.search(question) or _ACTUALS.search(question)):
            shape.comparison = True
            shape.metric_id = "department_budget"
            shape.secondary_id = "transaction_expenditure"
            shape.budget_stem = _budget_stem(question)
            shape.asks_exceeded = _EXCEEDED.search(question) is not None
            return
    if _PROJECT_EXP_CUE.search(question):
        shape.metric_id = "project_expenditure"
        return
    if _OPERATING_CUE.search(question):
        shape.metric_id = "operating_expenses"
        return
    if _TRANSACTION_CUE.search(question):
        shape.metric_id = "transaction_expenditure"
        return
    if _BUDGET_CUE.search(question) and _EXCEEDED.search(question):
        shape.comparison = True
        shape.metric_id = "department_budget"
        shape.secondary_id = "transaction_expenditure"
        shape.budget_stem = _budget_stem(question)
        shape.asks_exceeded = True
        return
    if _BUDGET_CUE.search(question):
        shape.metric_id = "department_budget"
        shape.budget_stem = _budget_stem(question)
        return
    payment = _PAYMENT_CUE.search(question) is not None and _PAID_INVOICE.search(question) is None
    invoice = _INVOICE_CUE.search(question) is not None
    lowered = question.lower()
    if invoice and "payment date" in lowered:
        shape.metric_id = "invoice_total"
        return
    if payment and "invoice date" in lowered:
        shape.metric_id = "payment"
        return
    if payment and invoice:
        shape.metric_id = None
        return
    if invoice and not payment:
        shape.metric_id = "invoice_total"
        return
    if payment:
        shape.metric_id = "payment"
        return
    if _EMPLOYEE_CUE.search(question):
        shape.metric_id = "employee_count"
        return
    if _PROJECT_COUNT_CUE.search(question):
        shape.metric_id = "project_count"
        return
    spendish = _SPEND_CUE.search(question) is not None or (
        _EXPENSE_WORD.search(question) is not None and _EXPENDITURE_WORD.search(question) is None
    )
    families = [
        metric
        for metric in ("transaction_expenditure", "operating_expenses", "project_expenditure")
        if index.by_metric[metric]
    ]
    ledger_specific = any(item.kind in {"amount", "department", "vendor"} for item in (shape.filters or []))
    if spendish and len(families) >= 2 and not ledger_specific:
        shape.metric_id = "transaction_expenditure"
        shape.named_choice = "ambiguous_spend"
        return
    if _EXPENDITURE_WORD.search(question) or _SPEND_CUE.search(question) or _EXPENSE_WORD.search(question):
        if index.by_metric["transaction_expenditure"]:
            shape.metric_id = "transaction_expenditure"
        elif shape.time_requested:
            shape.metric_id = "transaction_expenditure"
        return
    if _ACTUALS.search(question) and not _TRANSACTION_CUE.search(question):
        shape.metric_id = "transaction_expenditure"
        shape.named_choice = "ambiguous_spend"
        return


def _apply_choice(shape: _Shape, choice: str, index: MetricIndex) -> _Shape:
    key = _CHOICES.get(choice.strip().lower())
    if key == "transaction_expenditure":
        shape.metric_id = "transaction_expenditure"
        shape.named_choice = None
        shape.comparison = False
    elif key == "operating_expenses":
        shape.metric_id = "operating_expenses"
        shape.named_choice = None
        shape.comparison = False
    elif key == "project_expenditure":
        shape.metric_id = "project_expenditure"
        shape.named_choice = None
        shape.comparison = False
    elif key == "project_total":
        shape.metric_id = "project_expenditure"
        shape.grain = None
        shape.period_start = None
        shape.period_end = None
        shape.period_label = None
        shape.time_requested = False
        shape.named_choice = None
    elif key == "budget_quarterly":
        shape.metric_id = "department_budget"
        shape.budget_stem = "quarterly_allocation"
        shape.comparison = _COMPARE.search(choice) is not None or shape.comparison
    elif key == "budget_annual":
        shape.metric_id = "department_budget"
        shape.budget_stem = "annual_approved_budget"
    elif choice.strip().lower() == "expense date":
        shape.preferred_role = "expense_date"
        shape.metric_id = shape.metric_id or "transaction_expenditure"
    elif choice.strip().lower() == "transaction date":
        shape.preferred_role = "transaction_date"
        shape.metric_id = shape.metric_id or "transaction_expenditure"
    return shape


def _apply_period(question: str, shape: _Shape, today: date) -> None:
    if _LAST_QUARTER.search(question):
        start, end, label = _previous_quarter(today)
        shape.period_start = start
        shape.period_end = end
        shape.period_label = label
        return
    span = _RANGE.search(question)
    year_values = _calendar_years(question)
    quarter = _QUARTER_TOKEN.search(question)
    if span:
        start_year = int(span.group(1))
        end_year = int(span.group(2))
        shape.period_start = date(min(start_year, end_year), 1, 1)
        shape.period_end = date(max(start_year, end_year), 12, 31)
        shape.period_label = f"{min(start_year, end_year)} to {max(start_year, end_year)}"
        return
    if len(set(year_values)) > 1:
        shape.ambiguous_years = tuple(str(year) for year in dict.fromkeys(year_values))
        return
    year = year_values[0] if year_values else None
    why_change = bool(
        re.search(r"\bwhy\b", question, re.IGNORECASE)
        and re.search(
            r"\b(?:increase|decrease|increased|decreased|higher|lower|rose|fell|changed|change)\b",
            question,
            re.IGNORECASE,
        )
    )
    quarter_numbers = [int(match.group(1)) for match in re.finditer(r"\bq([1-4])\b", question, re.IGNORECASE)]
    compared_quarters = list(dict.fromkeys(quarter_numbers))
    if len(compared_quarters) == 2 and year is not None and _COMPARE.search(question):
        earlier, later = min(compared_quarters), max(compared_quarters)
        shape.focus_quarter = later
        shape.grain = shape.grain or "quarter"
        shape.period_start, _ = _quarter_bounds(year, earlier)
        _, shape.period_end = _quarter_bounds(year, later)
        shape.period_label = f"Q{earlier} to Q{later} {year}"
        return
    quarter_number = re.search(r"\bq([1-4])\b", question, re.IGNORECASE)
    if why_change and quarter_number and year is not None:
        shape.focus_quarter = int(quarter_number.group(1))
        shape.period_start = date(year, 1, 1)
        shape.period_end = date(year, 12, 31)
        shape.period_label = str(year)
        return
    if quarter and year is None and not re.search(r"\bby\s+quarters?\b|\bquarterly\b", question, re.IGNORECASE):
        # "by quarter" is a grain. A bare Q4 without a year is a filter we will not guess.
        if re.search(r"\b(?:in|for|during)\s+q[1-4]\b", question, re.IGNORECASE) or re.search(
            r"\bq[1-4]\b", question, re.IGNORECASE
        ):
            if shape.grain != "quarter" or re.search(r"\b(?:in|for|during)\s+q[1-4]\b", question, re.IGNORECASE):
                shape.named_choice = "needs_year"
                return
    if quarter and year is not None and re.search(r"\bq[1-4]\b", question, re.IGNORECASE):
        if not re.fullmatch(r"quarter", quarter.group(0), re.IGNORECASE):
            start, end = _quarter_bounds(year, int(quarter.group(1)))
            shape.period_start = start
            shape.period_end = end
            shape.period_label = f"Q{quarter.group(1)} {year}"
            return
    if year is not None:
        shape.period_start = date(year, 1, 1)
        shape.period_end = date(year, 12, 31)
        shape.period_label = str(year)


def _calendar_years(question: str) -> list[int]:
    """Years written as 2026, FY2026, or fiscal year 2026. Each year is kept once."""

    found: list[int] = []
    for match in re.finditer(r"\b(?:fy\s*|fiscal\s+year\s+)?((?:19|20)\d{2})\b", question, re.IGNORECASE):
        year = int(match.group(1))
        if year not in found:
            found.append(year)
    return found


def _grain(question: str) -> TimeGrain | None:
    if re.search(r"\b(?:by|per|each)\s+days?\b|\bdaily\b", question, re.IGNORECASE):
        return "day"
    if re.search(r"\b(?:by|per|each)\s+months?\b|\bmonthly\b", question, re.IGNORECASE):
        return "month"
    if re.search(r"\b(?:by|per|each|into)\s+quarters?\b|\bquarterly\b|\beach\s+quarter\b", question, re.IGNORECASE):
        return "quarter"
    if re.search(r"\b(?:by|per|each)\s+years?\b|\byearly\b|\bannually\b", question, re.IGNORECASE):
        return "year"
    return None


def _groups(question: str) -> tuple[str, ...]:
    found: list[str] = []
    if re.search(r"\b(?:which|what|by|per)\s+vendors?\b", question, re.IGNORECASE):
        found.append("vendor")
    if re.search(r"\b(?:by|per|which|rank|each|every)\s+departments?\b", question, re.IGNORECASE):
        found.append("department")
    if re.search(r"\b(?:by|per|which)\s+projects?\b|\bgrouped by project(?:_id)?\b", question, re.IGNORECASE):
        found.append("project")
    return tuple(found)


def _aggregation(question: str, shape: _Shape) -> AggregationMode:
    if shape.extreme or shape.grain or shape.group_by or shape.per_period:
        return "sum"
    if _TOTAL_WORD.search(question):
        return "sum"
    if shape.period_start and not re.search(r"\b(?:list|records|rows)\b", question, re.IGNORECASE):
        if _EXPENDITURE_WORD.search(question) or _SPEND_CUE.search(question) or _INVOICE_CUE.search(question) or _BUDGET_CUE.search(question) or _PAYMENT_CUE.search(question) or _OPERATING_CUE.search(question) or _EXPENSE_WORD.search(question):
            return "sum"
    if _SHOW_WORD.search(question):
        return "rows"
    return "sum"


def _filters(question: str, index: MetricIndex, *, reporting_currency: str | None = None) -> list[ParsedFilter]:
    found: list[ParsedFilter] = []
    amount = _AMOUNT.search(question)
    if amount:
        operator = _AMOUNT_OPS[amount.group(1).lower()]
        value = amount.group(2).replace(",", "")
        found.append(ParsedFilter("amount", operator, value, None))
    source_codes: list[str] = []
    for match in _SOURCE_CCY.finditer(question):
        code = normalize_currency(match.group(1) or match.group(2) or "")
        if code in CURRENCY_CODES:
            source_codes.append(code)
    for match in _AMOUNT_CCY.finditer(question):
        code = normalize_currency(match.group(2))
        if code in CURRENCY_CODES:
            source_codes.append(code)
    if reporting_currency is None:
        for code in dict.fromkeys(token.upper() for token in re.findall(r"\b[A-Za-z]{3}\b", question)):
            if code in CURRENCY_CODES:
                source_codes.append(code)
    for code in dict.fromkeys(source_codes):
        if reporting_currency and code == reporting_currency and not _SOURCE_CCY.search(question) and not _AMOUNT_CCY.search(question):
            continue
        found.append(ParsedFilter("currency", "eq", code, None))
    if len([item for item in found if item.kind == "currency"]) > 1:
        found.append(ParsedFilter("currency", "eq", "", None, "More than one currency was named."))
    excluded = _EXCLUDE.search(question)
    if excluded:
        found.append(ParsedFilter("department", "neq", excluded.group(1).strip(), None))
    else:
        department = None if _INVOICE_CUE.search(question) and not re.search(r"\bdepartments?\b", question, re.IGNORECASE) else _department_value(question)
        if department:
            found.append(ParsedFilter("department", "eq", department, None))
    if _INVOICE_CUE.search(question) and not any(item.kind == "vendor" for item in found):
        named = _FOR_VALUE.search(question)
        if named:
            vendor = _clean_department(named.group(1))
            if vendor:
                found.append(ParsedFilter("vendor", "eq", vendor, None))
    unsupported = _UNSUPPORTED_DIMENSION.search(question)
    if unsupported:
        label = unsupported.group(1).lower()
        value = unsupported.group(2).strip(" .,")
        found.append(
            ParsedFilter(
                label,
                "eq",
                value,
                None,
                f"The available data does not include a {label}, so I can't filter to {value}.",
            )
        )
    vendor = _VENDOR_VALUE.search(question)
    if vendor:
        value = vendor.group(1).strip(" .,")
        if value:
            found.append(ParsedFilter("vendor", "eq", value, None))
    if re.search(r"\bpaid\b", question, re.IGNORECASE) and not re.search(r"\bunpaid\b", question, re.IGNORECASE):
        if _INVOICE_CUE.search(question) or _PAID_INVOICE.search(question):
            found.append(ParsedFilter("status", "eq", "Paid", None))
    return found


_IN_DEPARTMENT = re.compile(
    r"\b(?:in|within|from)\s+(?:the\s+)?"
    r"([A-Za-z][A-Za-z0-9&'-]*(?:\s+(?:&|and)\s+[A-Za-z][A-Za-z0-9&'-]*|\s+[A-Za-z][A-Za-z0-9&'-]*){0,4})"
    r"(?:\s+(?:department|team|division))?\b",
    re.IGNORECASE,
)


def _department_value(question: str) -> str | None:
    for pattern in (
        _DEPT_BEFORE_METRIC,
        re.compile(
            r"\b([A-Za-z][A-Za-z&]+(?:\s+[A-Za-z][A-Za-z&]+)?)\s+"
            r"(?:expenditure|expenditures|expenses|expense|budget|budgets|invoices|invoice)\b",
            re.IGNORECASE,
        ),
        _FOR_VALUE,
        re.compile(
            r"\b(?:in|for)\s+(?:the\s+)?([A-Z][A-Za-z&]+(?:\s+[A-Z][A-Za-z&]+)?)\s+department\b"
        ),
        re.compile(r"\bfor\s+([A-Za-z][A-Za-z&]+)\b", re.IGNORECASE),
    ):
        match = pattern.search(question)
        if match is None:
            continue
        value = _clean_department(match.group(1))
        if value and not _time_name(value):
            return value
    for match in _IN_DEPARTMENT.finditer(question):
        value = _clean_department(match.group(1))
        if value and not _time_name(value):
            return value
    return None


_TIME_NAMES = frozenset(
    {
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "q1",
        "q2",
        "q3",
        "q4",
    }
)


def _time_name(value: str) -> bool:
    return value.lower() in _TIME_NAMES or bool(re.fullmatch(r"q[1-4]|\d{4}", value, re.IGNORECASE))


def _clean_department(value: str) -> str | None:
    parts = value.split()
    while parts and _department_stop(parts[0]):
        parts = parts[1:]
    while parts and _department_stop(parts[-1]):
        parts = parts[:-1]
    if not parts or any(_department_stop(part) for part in parts):
        return None
    return " ".join(parts)


def _department_stop(value: str) -> bool:
    return value.lower() in _NOT_DEPARTMENT or value.lower() in {"by", "per", "each"} or value.upper() in CURRENCY_CODES


def _attach_filters(shape: _Shape, binding: MetricBinding) -> tuple[ParsedFilter, ...]:
    attached: list[ParsedFilter] = []
    for item in shape.filters or []:
        if item.unresolved:
            attached.append(item)
            continue
        if item.kind == "currency" and binding.fixed_currency:
            if item.value.upper() == binding.fixed_currency:
                continue
            attached.append(
                ParsedFilter(
                    item.kind,
                    item.operator,
                    item.value,
                    None,
                    f"The {binding.dataset_label} currency is recorded as {binding.fixed_currency}, "
                    f"so I can't limit this answer to {item.value}. I won't assume one.",
                )
            )
            continue
        column = _filter_column(item, binding)
        if column is None:
            reason = _missing_filter_reason(item, binding)
            attached.append(ParsedFilter(item.kind, item.operator, item.value, None, reason))
        else:
            attached.append(ParsedFilter(item.kind, item.operator, item.value, column))
    if shape.period_start or shape.period_end:
        if binding.date_column is not None:
            attached.append(
                ParsedFilter(
                    "period",
                    "between",
                    shape.period_label or "",
                    binding.date_column,
                )
            )
        elif binding.period_year is not None and shape.period_start and shape.period_end:
            if shape.period_start.year == shape.period_end.year and binding.period_quarter is not None and shape.period_label and shape.period_label.startswith("Q"):
                attached.append(ParsedFilter("fiscal_year", "eq", str(shape.period_start.year), binding.period_year))
                attached.append(ParsedFilter("fiscal_quarter", "eq", shape.period_label.split()[0], binding.period_quarter))
            else:
                attached.append(ParsedFilter("fiscal_year", "eq", str(shape.period_start.year), binding.period_year))
        elif binding.metric_id == "project_expenditure":
            pass
        elif shape.time_requested and binding.metric_id == "transaction_expenditure":
            attached.append(
                ParsedFilter(
                    "period",
                    "between",
                    shape.period_label or "",
                    None,
                    "No compatible expenditure date is available for that period.",
                )
            )
    return tuple(attached)


def _filter_column(item: ParsedFilter, binding: MetricBinding) -> CatalogColumn | None:
    if item.kind == "amount":
        return binding.measure if binding.measure is not None and binding.measure.is_numeric else None
    if item.kind == "currency":
        return binding.currency_column
    if item.kind == "department":
        return _named_dimension(binding.table, "department", {"department", "department_name", "dept"})
    if item.kind == "vendor":
        return _named_dimension(binding.table, "vendor_name", {"vendor_name", "vendor", "supplier_name"})
    if item.kind == "status":
        return _named_dimension(binding.table, None, {"payment_status", "invoice_status", "status"})
    return None


def _missing_filter_reason(item: ParsedFilter, binding: MetricBinding) -> str:
    subject = binding.dataset_label
    if item.kind == "currency":
        return (
            f"The {subject} does not record a currency, so I can't limit this answer to {item.value}. "
            "I won't assume one."
        )
    if item.kind == "department":
        return f"The {subject} does not include a department, so I can't filter to {item.value}."
    if item.kind == "vendor":
        return f"The {subject} does not include a vendor, so I can't filter to {item.value}."
    if item.kind == "amount":
        return f"The {subject} does not include a numeric amount I can compare with {item.value}."
    if item.kind == "status":
        return f"The {subject} does not include a payment status, so I can't limit this to {item.value} records."
    if item.kind == "currency" and not item.value:
        return "More than one currency was named. Tell me which currency to use."
    return "That filter does not map to a column in the selected dataset."


def _unresolved(filters: Sequence[ParsedFilter]) -> QuestionUnderstanding | None:
    bad = [item for item in filters if not item.resolved and item.kind != "period"]
    # period filters with a column are resolved; unresolved period is a block
    bad.extend(item for item in filters if item.unresolved)
    if not bad:
        return None
    currencies = [item for item in bad if item.kind == "currency" and item.value]
    if len([item for item in filters if item.kind == "currency"]) > 1:
        return _clarify("Which currency should I use? I won't combine or guess between them.")
    return _clarify(bad[0].unresolved or "That filter is not supported by the available data.")


def build_plan(
    understanding: QuestionUnderstanding,
    binding: MetricBinding,
    *,
    comparison_side: str | None = None,
) -> StructuredQueryPlan | None:
    """Compile one validated-ready plan. Returns None when the shape is incomplete."""

    table = binding.table
    selections: list[ColumnSelection] = []
    filters: list[FilterCondition] = []
    ranges: list[DateRangeFilter] = []
    grain = understanding.grain
    if understanding.aggregation != "rows":
        if grain and binding.date_column is not None:
            selections.append(
                ColumnSelection(table_id=table.id, column_id=binding.date_column.id, alias="period", time_grain=grain)
            )
        elif grain == "year" and binding.date_column is None and binding.period_year is not None:
            selections.append(ColumnSelection(table_id=table.id, column_id=binding.period_year.id, alias="period_year"))
        elif grain == "quarter" and binding.period_year is not None and binding.period_quarter is not None:
            selections.append(ColumnSelection(table_id=table.id, column_id=binding.period_year.id, alias="period_year"))
            selections.append(
                ColumnSelection(table_id=table.id, column_id=binding.period_quarter.id, alias="period_quarter")
            )
        elif "period" in understanding.group_by and binding.period_year is not None and binding.period_quarter is not None:
            selections.append(ColumnSelection(table_id=table.id, column_id=binding.period_year.id, alias="period_year"))
            selections.append(
                ColumnSelection(table_id=table.id, column_id=binding.period_quarter.id, alias="period_quarter")
            )
        for dimension in understanding.group_by:
            if dimension == "period":
                continue
            column = _filter_column(ParsedFilter(dimension if dimension != "vendor" else "vendor", "eq", "", None), binding)
            if dimension == "department":
                column = _named_dimension(table, "department", {"department", "department_name", "dept"})
            if dimension == "vendor":
                column = _named_dimension(table, "vendor_name", {"vendor_name", "vendor", "supplier_name"})
            if dimension == "project":
                column = _project_column(table)
            if column is None:
                return None
            selections.append(ColumnSelection(table_id=table.id, column_id=column.id, alias=dimension))
        if binding.currency_column is not None and not any(item.kind == "currency" for item in understanding.filters):
            if understanding.aggregation != "count":
                selections.append(
                    ColumnSelection(table_id=table.id, column_id=binding.currency_column.id, alias="currency_code")
                )
        if (
            understanding.reporting_currency
            and binding.date_column is not None
            and understanding.aggregation != "count"
            and not any(item.alias == "fx_date" for item in selections)
            and not any(item.alias == "period" and item.time_grain == "day" for item in selections)
        ):
            selections.append(
                ColumnSelection(table_id=table.id, column_id=binding.date_column.id, alias="fx_date", time_grain="day")
            )
        if (
            understanding.reporting_currency
            and binding.date_column is None
            and binding.period_year is not None
            and binding.period_quarter is not None
            and understanding.aggregation != "count"
            and not any(item.alias == "period_year" for item in selections)
        ):
            selections.append(ColumnSelection(table_id=table.id, column_id=binding.period_year.id, alias="period_year"))
            selections.append(
                ColumnSelection(table_id=table.id, column_id=binding.period_quarter.id, alias="period_quarter")
            )
    else:
        for column, alias in _row_columns(binding):
            selections.append(ColumnSelection(table_id=table.id, column_id=column.id, alias=alias))
    if understanding.period_start is not None and binding.date_column is not None:
        ranges.append(
            DateRangeFilter(
                table_id=table.id,
                column_id=binding.date_column.id,
                start=understanding.period_start,
                end=understanding.period_end,
            )
        )
    elif understanding.period_start is not None and binding.period_year is not None:
        filters.append(
            FilterCondition(
                table_id=table.id,
                column_id=binding.period_year.id,
                operator="eq",
                value=understanding.period_start.year,
            )
        )
        if (
            binding.period_quarter is not None
            and understanding.period_label
            and understanding.period_label.startswith("Q")
        ):
            filters.append(
                FilterCondition(
                    table_id=table.id,
                    column_id=binding.period_quarter.id,
                    operator="eq",
                    value=understanding.period_label.split()[0],
                )
            )
    for item in understanding.filters:
        if item.kind in {"period", "fiscal_year", "fiscal_quarter"}:
            continue
        column = _filter_column(ParsedFilter(item.kind, item.operator, item.value, None), binding)
        if column is None:
            if comparison_side == "right":
                continue
            return None
        if item.operator == "in":
            filters.append(
                FilterCondition(
                    table_id=table.id,
                    column_id=column.id,
                    operator="in",
                    values=[part.strip() for part in item.value.split("|") if part.strip()],
                )
            )
            continue
        filters.append(
            FilterCondition(
                table_id=table.id,
                column_id=column.id,
                operator=item.operator if item.operator in {"eq", "neq", "gt", "gte", "lt", "lte"} else "eq",
                value=_filter_value(item),
            )
        )
    aggregations: list[AggregationSpec] = []
    if understanding.aggregation == "count":
        identity = understanding.distinct_column
        if identity is None and understanding.metric_id == "employee_count":
            identity = _identity_column(table)
        if identity is not None:
            aggregations.append(
                AggregationSpec(
                    function="count",
                    table_id=table.id,
                    column_id=identity.id,
                    distinct=True,
                    alias="record_count",
                )
            )
        else:
            aggregations.append(AggregationSpec(function="count", table_id=table.id, alias="record_count"))
    elif understanding.aggregation in {"sum", "max"} and binding.measure is not None and understanding.aggregation != "rows":
        function = "max" if understanding.aggregation == "max" else "sum"
        aggregations.append(
            AggregationSpec(
                function=function,
                table_id=table.id,
                column_id=binding.measure.id,
                alias="total_amount",
            )
        )
        if understanding.reporting_currency:
            aggregations.append(AggregationSpec(function="count", table_id=table.id, alias="source_row_count"))
    elif understanding.aggregation == "rows" and not selections:
        return None
    if understanding.aggregation != "rows" and not aggregations:
        return None
    intent = _intent_text(understanding, binding, comparison_side)
    plan = StructuredQueryPlan(
        interpreted_intent=intent,
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=selections,
        aggregations=aggregations,
        filters=FilterGroup(logic="and", conditions=filters) if filters else None,
        date_ranges=ranges,
        group_by=list(selections) if aggregations else [],
        limit=MAX_LIMIT if aggregations else 50,
    )
    if understanding.reporting_currency and aggregations:
        plan.limit = FX_CONVERSION_LIMIT
    return plan



def _execute_with_catalog(
    session: Session,
    workspace_id: UUID,
    runner: ExecutePlan,
    plan: StructuredQueryPlan,
    question_for_policy: str,
    catalog: WorkspaceCatalog,
) -> tuple[ValidatedPlan, ExecutionResult]:
    validated = validate_plan(plan, catalog)
    check_temporal_compatibility(question_for_policy, validated)
    result = runner(session, workspace_id, validated)
    return validated, result


def _needs_period_slices(understanding: QuestionUnderstanding, binding: MetricBinding) -> bool:
    return bool(
        understanding.per_period
        and understanding.extreme
        and understanding.grain
        and binding.currency_column is not None
        and understanding.group_by
        and not any(item.kind == "currency" for item in understanding.filters)
    )


def _answer_period_extreme(
    session: Session,
    workspace_id: UUID,
    question: str,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding,
    binding: MetricBinding,
    runner: ExecutePlan,
    started: float,
    timeout_ms: int,
) -> StructuredQueryResponse | None:
    """Pick each period's winner without mixing currencies or truncating the groups."""

    grain = understanding.grain
    if grain is None or binding.date_column is None or binding.currency_column is None or binding.measure is None:
        return None
    table = binding.table
    probe_select = [
        ColumnSelection(table_id=table.id, column_id=binding.date_column.id, alias="period", time_grain=grain),
        ColumnSelection(table_id=table.id, column_id=binding.currency_column.id, alias="currency_code"),
    ]
    probe = StructuredQueryPlan(
        interpreted_intent=f"Count {binding.label} groups by {grain} and currency",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=probe_select,
        aggregations=[AggregationSpec(function="count", table_id=table.id, alias="record_count")],
        group_by=list(probe_select),
        limit=MAX_LIMIT,
    )
    _probe_validated, probe_result = _execute_with_catalog(
        session,
        workspace_id,
        runner,
        probe,
        policy_question(binding.metric_id, grain),
        catalog,
    )
    if probe_result.truncated:
        return _message_response(
            question,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=(
                "There are too many period and currency groups to identify a winner in each one "
                "without leaving some groups out. No winner was selected."
            ),
            intent=understanding.metric_label,
        )
    sentences: list[str] = []
    winner_rows: list[dict[str, object]] = []
    matched = 0
    truncated = False
    for row in probe_result.rows:
        code = str(row.get("currency_code") or "").strip().upper()
        period = str(row.get("period") or "").strip()
        bounds = _labeled_period(period, grain)
        if code not in CURRENCY_CODES or bounds is None:
            continue
        start, end = bounds
        slice_plan = _slice_plan(understanding, binding, code, start, end)
        if slice_plan is None:
            return None
        _validated, result = _execute_with_catalog(
            session,
            workspace_id,
            runner,
            slice_plan,
            policy_question(binding.metric_id, grain, period=True),
            catalog,
        )
        matched += result.matched_record_count
        if result.truncated:
            truncated = True
            sentences.append(
                f"The {code} groups for {period} were truncated, so no winner was selected for that slice."
            )
            continue
        sentence, picked = _pick(understanding, result.rows, code, period, understanding.extreme or "max")
        sentences.append(sentence)
        winner_rows.extend(picked)
    if not sentences:
        return _message_response(
            question,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=f"No {binding.label} groups were available to compare.",
            intent=understanding.metric_label,
        )
    source = f"{binding.dataset_label} version {table.version_number}"
    if truncated:
        answer = (
            "At least one currency and period had too many groups to identify a winner, "
            "so no winner was selected."
        )
    else:
        answer = " ".join(sentences) + f" Source: {source}. Currencies were not combined."
    columns = [
        ResultColumnView(key="metric", label="Metric", data_type="string"),
        ResultColumnView(key="currency", label="Currency", data_type="string"),
        ResultColumnView(key="period", label="Period", data_type="string"),
        ResultColumnView(key="group", label="Group", data_type="string"),
        ResultColumnView(key="amount", label="Amount", data_type="decimal", is_aggregation=True),
    ]
    return StructuredQueryResponse(
        status="answered" if not truncated else "unsupported",
        question=question,
        interpreted_intent=understanding.metric_label,
        answer=answer if not truncated else " ".join(sentences),
        datasets_used=[
            DatasetSourceRefView(
                dataset_id=table.dataset_id,
                dataset_name=table.dataset_name,
                version_id=table.version_id,
                version_number=table.version_number,
                table_id=table.id,
                table_name=table.name,
                filename=table.filename,
            )
        ],
        columns=columns if winner_rows and not truncated else [],
        rows=winner_rows if not truncated else [],
        row_count=len(winner_rows) if not truncated else 0,
        matched_record_count=matched,
        total_row_count=len(winner_rows),
        dataset_statuses=_status_views(catalog),
        execution=_execution(started, timeout_ms, limit=MAX_LIMIT, truncated=truncated, catalog=catalog),
        grounded_answer=True,
    )


def _slice_plan(
    understanding: QuestionUnderstanding,
    binding: MetricBinding,
    currency: str,
    start: date,
    end: date,
) -> StructuredQueryPlan | None:
    table = binding.table
    if binding.measure is None or binding.currency_column is None or binding.date_column is None:
        return None
    selections: list[ColumnSelection] = []
    filters: list[FilterCondition] = [
        FilterCondition(
            table_id=table.id,
            column_id=binding.currency_column.id,
            operator="eq",
            value=currency,
        )
    ]
    for dimension in understanding.group_by:
        if dimension == "project":
            column = _project_column(table)
        else:
            column = _named_dimension(
                table,
                "department" if dimension == "department" else "vendor_name",
                {"department", "department_name", "dept"}
                if dimension == "department"
                else {"vendor_name", "vendor", "supplier_name"},
            )
        if column is None:
            return None
        selections.append(ColumnSelection(table_id=table.id, column_id=column.id, alias=dimension))
    for item in understanding.filters:
        if item.kind in {"period", "currency", "fiscal_year", "fiscal_quarter"}:
            continue
        column = _filter_column(ParsedFilter(item.kind, item.operator, item.value, None), binding)
        if column is None:
            return None
        filters.append(
            FilterCondition(
                table_id=table.id,
                column_id=column.id,
                operator=item.operator if item.operator in {"eq", "neq", "gt", "gte", "lt", "lte"} else "eq",
                value=_filter_value(item),
            )
        )
    return StructuredQueryPlan(
        interpreted_intent=f"{binding.label} by {understanding.grain} for {currency}",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=selections,
        aggregations=[
            AggregationSpec(function="sum", table_id=table.id, column_id=binding.measure.id, alias="total_amount")
        ],
        filters=FilterGroup(logic="and", conditions=filters),
        date_ranges=[
            DateRangeFilter(
                table_id=table.id,
                column_id=binding.date_column.id,
                start=start,
                end=end,
            )
        ],
        group_by=list(selections),
        limit=MAX_LIMIT,
    )


def _labeled_period(label: str, grain: TimeGrain) -> tuple[date, date] | None:
    if grain == "quarter":
        match = re.fullmatch(r"(\d{4})-Q([1-4])", label)
        if match is None:
            return None
        return _quarter_bounds(int(match.group(1)), int(match.group(2)))
    if grain == "year":
        match = re.fullmatch(r"(\d{4})", label)
        if match is None:
            return None
        year = int(match.group(1))
        return date(year, 1, 1), date(year, 12, 31)
    if grain == "month":
        match = re.fullmatch(r"(\d{4})-(\d{2})", label)
        if match is None:
            return None
        year, month = int(match.group(1)), int(match.group(2))
        last = calendar.monthrange(year, month)[1]
        return date(year, month, 1), date(year, month, last)
    return None


def _answer_single(  # type: ignore[no-redef]
    session: Session,
    workspace_id: UUID,
    question: str,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding,
    runner: ExecutePlan,
    started: float,
    timeout_ms: int,
    rates: RateBook | None = None,
    today: date | None = None,
) -> StructuredQueryResponse | None:
    binding = understanding.primary
    if binding is None:
        return None
    if _needs_period_slices(understanding, binding):
        return _answer_period_extreme(
            session,
            workspace_id,
            question,
            catalog,
            understanding,
            binding,
            runner,
            started,
            timeout_ms,
        )
    plan = build_plan(understanding, binding)
    if plan is None:
        return None
    validated, result = _execute_with_catalog(
        session,
        workspace_id,
        runner,
        plan,
        policy_question(
            binding.metric_id,
            understanding.grain,
            period=understanding.period_start is not None,
        ),
        catalog,
    )
    if understanding.reporting_currency and result.truncated:
        return _message_response(
            question,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=(
                "Historical conversion needs every original-currency observation in the period. "
                "The grouped result was truncated, so no converted total was produced."
            ),
            intent=understanding.metric_label,
            validated=validated,
        )
    if understanding.extreme:
        if result.truncated:
            return _message_response(
                question,
                catalog,
                started,
                timeout_ms,
                status="unsupported",
                message=(
                    "The grouped result was truncated at the row limit, so I can't identify the highest "
                    "value without missing groups. No winner was selected."
                ),
                intent=understanding.metric_label,
                validated=validated,
            )
        if understanding.per_period:
            answer, rows, columns = _winners_answer(understanding, binding, result)
        else:
            answer, rows, columns = _extreme_answer(understanding, binding, result)
    else:
        answer = _summary_answer(understanding, binding, result)
        rows = [dict(row) for row in result.rows]
        columns = _result_columns(validated)
    conversion_view = None
    valuation_view = None
    same_currency = (
        understanding.reporting_currency
        and binding.fixed_currency == understanding.reporting_currency
        and binding.currency_column is None
    )
    if same_currency:
        if understanding.valuation_purpose in {"accounting", "settlement"}:
            from relay.fx.valuation import accept_rate
            from relay.structured.query.fx_answer import valuation_from_decision

            decision = accept_rate(
                purpose=understanding.valuation_purpose,
                policy=_policy_for(session, workspace_id),
                mode=understanding.conversion_mode or "historical",
                rate_type="identity",
                provider="identity",
                derived=False,
                observation_date=today or date.today(),
                as_of=None,
            )
            return _message_response(
                question,
                catalog,
                started,
                timeout_ms,
                status="unsupported",
                message=decision.message,
                intent=understanding.metric_label,
                validated=validated,
                valuation=valuation_from_decision(decision),
            )
        answer = (
            f"{answer} Requested reporting currency {understanding.reporting_currency} matches the source "
            "currency, so no conversion was applied."
        )
    elif understanding.reporting_currency and understanding.aggregation in {"sum", "max"} and not understanding.extreme:
        book = rates if rates is not None else _rate_book(session, workspace_id)
        from relay.structured.query.fx_answer import (
            convert_executed_rows,
            valuation_from_decision,
            valuation_from_provenance,
        )

        rules = _policy_for(session, workspace_id)
        try:
            rows, columns, conversion_view, answer, missing_fx = convert_executed_rows(
                rows,
                understanding,
                binding,
                book,
                today=today or date.today(),
                allow_refresh=rates is None,
                policy=rules,
            )
        except FxError as exc:
            decision = getattr(exc, "decision", None)
            return _message_response(
                question,
                catalog,
                started,
                timeout_ms,
                status="clarification_needed" if exc.code == "mixed_conversion_modes" else "unsupported",
                message=exc.message,
                intent=understanding.metric_label,
                validated=validated,
                valuation=valuation_from_decision(decision) if decision is not None else None,
            )
        valuation_view = valuation_from_provenance(conversion_view)
    if understanding.result_limit and not understanding.extreme:
        if result.truncated:
            return _message_response(
                question,
                catalog,
                started,
                timeout_ms,
                status="unsupported",
                message=(
                    "The grouped result was truncated, so I can't take the top rows without dropping groups. "
                    "No partial ranking was returned."
                ),
                intent=understanding.metric_label,
                validated=validated,
            )
        rows = _top_amount_rows(rows, understanding.result_limit)
        answer = (
            f"Top {understanding.result_limit} for the same metric, grain, currency, and filters. {answer}"
        )
    if understanding.explain and "do not establish a cause" not in answer and "does not prove a cause" not in answer:
        answer = (
            answer.rstrip()
            + " These records show the figures for the same metric and period. They do not establish a cause."
        )
    return _answered(
        question,
        catalog,
        started,
        timeout_ms,
        answer=answer,
        intent=plan.interpreted_intent,
        validated=validated,
        result=result,
        rows=rows,
        columns=columns,
        plan=plan,
        conversion=conversion_view,
        valuation=valuation_view if understanding.reporting_currency and not same_currency else None,
    )


def _answer_comparison(  # type: ignore[no-redef]
    session: Session,
    workspace_id: UUID,
    question: str,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding,
    runner: ExecutePlan,
    started: float,
    timeout_ms: int,
    rates: RateBook | None = None,
    today: date | None = None,
) -> StructuredQueryResponse | None:
    left = understanding.bindings[0]
    right = understanding.secondary[0]
    group = understanding.group_by
    if left.metric_id == "department_budget" and "department" not in group:
        group = (*group, "department")
    requested = understanding.grain
    grain, grain_note = _comparison_grain(understanding, left, right)
    right_group = group
    if _named_dimension(right.table, "department", {"department", "department_name", "dept"}) is None:
        right_group = tuple(item for item in group if item != "department")
    left_understanding = replace(understanding, grain=grain, group_by=group)
    right_understanding = QuestionUnderstanding(
        action="answer",
        metric_id=right.metric_id,
        metric_label=right.label,
        bindings=(right,),
        grain=grain,
        period_start=understanding.period_start,
        period_end=understanding.period_end,
        period_label=understanding.period_label,
        filters=understanding.filters,
        group_by=right_group,
        aggregation="sum",
    )
    left_plan = build_plan(left_understanding, left, comparison_side="left")
    right_plan = build_plan(right_understanding, right, comparison_side="right")
    if left_plan is None or right_plan is None:
        return None
    left_validated, left_result = _execute_with_catalog(
        session,
        workspace_id,
        runner,
        left_plan,
        policy_question(left.metric_id, grain, period=understanding.period_start is not None),
        catalog,
    )
    right_validated, right_result = _execute_currency_safe(
        session,
        workspace_id,
        runner,
        right_plan,
        right,
        right_understanding,
        policy_question(right.metric_id, grain, period=understanding.period_start is not None),
        catalog,
    )
    if right_result is None or left_result.truncated or right_result.truncated:
        return _message_response(
            question,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=(
                "The comparison result was truncated at the row limit, so the periods are incomplete. "
                "No variance was calculated."
            ),
            intent=understanding.metric_label,
        )
    compatible, reason = _comparison_compatibility(left, right)
    alignment = align_series(
        _amount_points(left, left_result, understanding.period_label or ""),
        _amount_points(right, right_result, understanding.period_label or ""),
        definitions_compatible=compatible,
        incompatibility_reason=reason,
    )
    answer = render_alignment(alignment, exceeded_requested=understanding.asks_exceeded)
    if grain_note:
        answer = f"{grain_note} {answer}"
    if requested and grain is None:
        answer = (
            f"A {requested} breakdown is not available on both sources, so the figures were not split that way. "
            + answer
        )
    rows = _alignment_rows(alignment)
    columns = [
        ResultColumnView(key="period", label="Period", data_type="string"),
        ResultColumnView(key="group", label="Group", data_type="string"),
        ResultColumnView(key="left_metric", label="Baseline metric", data_type="string"),
        ResultColumnView(key="left_amount", label=f"{left.label} amount", data_type="decimal", is_aggregation=True),
        ResultColumnView(key="left_currency", label=f"{left.label} currency", data_type="string"),
        ResultColumnView(key="right_metric", label="Actual metric", data_type="string"),
        ResultColumnView(key="right_amount", label=f"{right.label} amount", data_type="decimal", is_aggregation=True),
        ResultColumnView(key="right_currency", label=f"{right.label} currency", data_type="string"),
        ResultColumnView(key="comparable", label="Comparable", data_type="string"),
        ResultColumnView(key="variance", label="Variance (actual − baseline)", data_type="decimal", is_aggregation=True),
        ResultColumnView(key="variance_percent", label="Variance percent", data_type="decimal", is_aggregation=True),
        ResultColumnView(key="limitation", label="Limitation", data_type="string"),
    ]
    view = FinancialComparisonView(
        mode=alignment.mode,
        comparable=alignment.comparable,
        variance_calculated=alignment.variance_calculated,
        reason=alignment.reason,
        sign_convention=alignment.sign_convention,
        period_start=understanding.period_start,
        period_end=understanding.period_end,
        left_metric=left.label,
        right_metric=right.label,
        left_dataset=left.dataset_label,
        right_dataset=right.dataset_label,
        left_date_dimension=_date_dimension(left),
        right_date_dimension=_date_dimension(right),
        left_currency=left.fixed_currency,
        right_currency=right.fixed_currency,
        missing_periods=list(alignment.missing_periods),
        unmatched_groups=list(alignment.unmatched_groups),
    )
    warnings = [alignment.reason]
    if grain_note:
        warnings.append(grain_note)
    if not alignment.variance_calculated:
        warnings.append("No variance was calculated.")
    return StructuredQueryResponse(
        status="answered",
        question=question,
        interpreted_intent=understanding.metric_label,
        answer=answer,
        datasets_used=_datasets_used(left_validated) + _datasets_used(right_validated),
        columns_used=_columns_used(left_validated) + _columns_used(right_validated),
        applied_filters=list(dict.fromkeys([*left_validated.applied_filters, *right_validated.applied_filters])),
        columns=columns if rows else [],
        rows=rows,
        row_count=len(rows),
        matched_record_count=left_result.matched_record_count + right_result.matched_record_count,
        total_row_count=len(rows),
        warnings=list(dict.fromkeys(warnings)),
        dataset_statuses=_status_views(catalog),
        execution=_execution(
            started,
            timeout_ms,
            limit=MAX_LIMIT,
            truncated=False,
            catalog=catalog,
        ),
        grounded_answer=True,
        comparison=view,
        continuity=memory_from_understanding(left_understanding),
    )


def _execute_currency_safe(
    session: Session,
    workspace_id: UUID,
    runner: ExecutePlan,
    plan: StructuredQueryPlan,
    binding: MetricBinding,
    understanding: QuestionUnderstanding,
    question_for_policy: str,
    catalog: WorkspaceCatalog,
) -> tuple[ValidatedPlan, ExecutionResult] | tuple[None, None]:
    """Run one grouped query per currency so a wide currency breakdown is not truncated."""

    if binding.currency_column is None or any(item.kind == "currency" for item in understanding.filters):
        return _execute_with_catalog(session, workspace_id, runner, plan, question_for_policy, catalog)
    table = binding.table
    probe_select = [
        ColumnSelection(table_id=table.id, column_id=binding.currency_column.id, alias="currency_code")
    ]
    probe = StructuredQueryPlan(
        interpreted_intent=f"{binding.label} currencies",
        source=plan.source,
        select=probe_select,
        aggregations=[AggregationSpec(function="count", table_id=table.id, alias="record_count")],
        filters=plan.filters,
        date_ranges=list(plan.date_ranges),
        group_by=list(probe_select),
        limit=MAX_LIMIT,
    )
    _probe_validated, probe_result = _execute_with_catalog(
        session,
        workspace_id,
        runner,
        probe,
        f"{binding.label} currencies",
        catalog,
    )
    if probe_result.truncated:
        return None, None
    codes = []
    for row in probe_result.rows:
        code = str(row.get("currency_code") or "").strip()
        if code:
            codes.append(code)
    if len(codes) <= 1:
        return _execute_with_catalog(session, workspace_id, runner, plan, question_for_policy, catalog)
    combined: list[dict] = []
    matched = 0
    validated: ValidatedPlan | None = None
    for code in codes:
        conditions = list(plan.filters.conditions) if plan.filters is not None else []
        conditions.append(
            FilterCondition(
                table_id=table.id,
                column_id=binding.currency_column.id,
                operator="eq",
                value=code,
            )
        )
        sliced = plan.model_copy(update={"filters": FilterGroup(logic="and", conditions=conditions)})
        validated, result = _execute_with_catalog(
            session, workspace_id, runner, sliced, question_for_policy, catalog
        )
        if result.truncated:
            return validated, replace_result_truncated(result)
        combined.extend(dict(row) for row in result.rows)
        matched += result.matched_record_count
    base = validate_plan(plan, catalog)
    check_temporal_compatibility(question_for_policy, base)
    return base, ExecutionResult(
        rows=tuple(combined),
        matched_record_count=matched,
        total_row_count=len(combined),
        truncated=False,
        duration_ms=0,
        statement_timeout_ms=probe_result.statement_timeout_ms,
        exclusions=probe_result.exclusions,
        warnings=(),
        currencies_observed=tuple(codes),
    )


def replace_result_truncated(result: ExecutionResult) -> ExecutionResult:
    return ExecutionResult(
        rows=(),
        matched_record_count=result.matched_record_count,
        total_row_count=result.total_row_count,
        truncated=True,
        duration_ms=result.duration_ms,
        statement_timeout_ms=result.statement_timeout_ms,
        exclusions=result.exclusions,
        warnings=result.warnings,
        currencies_observed=result.currencies_observed,
    )


def _comparison_grain(
    understanding: QuestionUnderstanding,
    left: MetricBinding,
    right: MetricBinding,
) -> tuple[TimeGrain | None, str | None]:
    requested = understanding.grain
    if requested is not None:
        if _grain_supported(left, requested) and _grain_supported(right, requested):
            return requested, None
        return None, (
            f"A {requested} breakdown is not available on both {left.label} ({_date_dimension(left) or 'no period'}) "
            f"and {right.label} ({_date_dimension(right) or 'no period'})."
        )
    preferred: TimeGrain | None = None
    if {left.metric_id, right.metric_id} == {"operating_expenses", "transaction_expenditure"}:
        preferred = "quarter"
    elif left.metric_id == "department_budget" and left.measure_stem == "quarterly_allocation":
        preferred = "quarter"
    elif left.metric_id == "department_budget" and (left.measure_stem or "") in _ANNUAL_BUDGETS:
        preferred = "year"
    if preferred is not None and _grain_supported(left, preferred) and _grain_supported(right, preferred):
        return preferred, None
    return None, None


def _grain_supported(binding: MetricBinding, grain: TimeGrain) -> bool:
    if binding.date_column is not None:
        return True
    if grain == "quarter" and binding.period_year is not None and binding.period_quarter is not None:
        return True
    if grain == "year" and binding.period_year is not None:
        return True
    return False


def _comparison_compatibility(left: MetricBinding, right: MetricBinding) -> tuple[bool, str]:
    pair = {left.metric_id, right.metric_id}
    if pair == {"operating_expenses", "transaction_expenditure"}:
        return False, (
            "Reported operating expenses and transaction expenditure are different metrics. "
            "Shared quarters are shown together. Amounts were not subtracted, and no currency was converted or inferred."
        )
    if left.metric_id == "department_budget" and right.metric_id == "transaction_expenditure":
        if left.fixed_currency or left.currency_column is not None:
            return True, ""
        return False, (
            f"The {left.dataset_label} does not record a currency. "
            "Budget and actual expenditure are shown separately. "
            "No budget variance is available."
        )
    return False, "These metrics are not the same financial measure, so no variance was calculated."


def _top_amount_rows(rows: list[dict[str, object]], limit: int) -> list[dict[str, object]]:
    def amount(row: dict[str, object]) -> Decimal:
        value = row.get("total_amount", row.get("converted_amount"))
        try:
            return Decimal(str(value))
        except Exception:
            return Decimal("-1")

    ranked = sorted(rows, key=amount, reverse=True)
    return ranked[:limit]


def _date_dimension(binding: MetricBinding) -> str:
    if binding.date_column is not None:
        return binding.date_column.source_name
    parts = [column.source_name for column in (binding.period_year, binding.period_quarter) if column is not None]
    return "/".join(parts)


def _amount_points(binding: MetricBinding, result: ExecutionResult, fallback_period: str) -> list[AmountPoint]:
    points: list[AmountPoint] = []
    for row in result.rows:
        amount = _number(row.get("total_amount"))
        if amount is None:
            continue
        currency = _currency_of(row, binding)
        if currency == "Not recorded":
            currency = None
        period = normalize_period(_period_of(row)) or normalize_period(fallback_period)
        points.append(
            AmountPoint(
                metric=binding.label,
                dataset=binding.dataset_label,
                period=period,
                group=_group_of(row),
                currency=currency,
                amount=amount,
                date_dimension=_date_dimension(binding),
            )
        )
    return points


def _alignment_rows(alignment: Alignment) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for row in alignment.rows:
        rows.append(
            {
                "period": row.period,
                "group": row.group,
                "left_metric": row.left_metric,
                "left_amount": money(row.left_amount) or "",
                "left_currency": row.left_currency or "Not recorded",
                "right_metric": row.right_metric,
                "right_amount": money(row.right_amount) or "",
                "right_currency": row.right_currency or "Not recorded",
                "comparable": "Yes" if row.comparable else "No",
                "variance": money(row.variance) or "",
                "variance_percent": money(row.variance_percent) or "",
                "limitation": row.limitation,
            }
        )
    return rows


def memory_from_understanding(understanding: QuestionUnderstanding) -> StructuredMemory | None:
    if understanding.action != "answer" or understanding.metric_id not in _MEMORY_METRICS:
        return None
    binding = understanding.bindings[0] if understanding.bindings else None
    secondary = understanding.secondary[0].metric_id if understanding.secondary else None
    filters = [
        MemoryFilter(kind=item.kind, operator=item.operator, value=item.value)
        for item in understanding.filters
        if item.kind in {"department", "vendor", "currency", "amount", "status"} and item.value
    ]
    return StructuredMemory(
        metric_id=understanding.metric_id,
        secondary_metric_id=secondary,
        budget_stem=understanding.budget_stem,
        grain=understanding.grain,
        period_start=understanding.period_start,
        period_end=understanding.period_end,
        period_label=understanding.period_label,
        group_by=[item for item in understanding.group_by if item in {"department", "vendor", "period", "project"}],
        filters=filters,
        comparison=understanding.comparison,
        aggregation=understanding.aggregation,
        dataset_name=binding.table.dataset_name if binding is not None else None,
        reporting_currency=understanding.reporting_currency,
        conversion_mode=understanding.conversion_mode,
        valuation_purpose=understanding.valuation_purpose,
        result_limit=understanding.result_limit,
    )


def _ensure_continuity(
    response: StructuredQueryResponse | None,
    understanding: QuestionUnderstanding,
) -> StructuredQueryResponse | None:
    if response is None or response.status != "answered" or response.continuity is not None:
        return response
    memory = memory_from_understanding(understanding)
    if memory is None:
        return response
    return response.model_copy(update={"continuity": memory})


_MEMORY_METRICS = frozenset(
    {
        "transaction_expenditure",
        "operating_expenses",
        "project_expenditure",
        "department_budget",
        "invoice_total",
        "payment",
        "employee_count",
        "project_count",
    }
)


def continue_from_memory(
    memory: StructuredMemory,
    follow: str,
    catalog: WorkspaceCatalog,
    *,
    today: date,
    headcount_dataset_id: UUID | None = None,
    headcount_unavailable_reason: str | None = None,
    reporting_currency_code: str | None = None,
) -> QuestionUnderstanding:
    """Reapply a follow-up onto the previous metric when the catalog still has that dataset."""

    if memory.metric_id not in _MEMORY_METRICS:
        return QuestionUnderstanding(action="defer")
    if _complete_employee_question(follow):
        standalone = understand_question(
            follow,
            catalog,
            today=today,
            headcount_dataset_id=headcount_dataset_id,
            headcount_unavailable_reason=headcount_unavailable_reason,
            reporting_currency_code=reporting_currency_code,
        )
        pinned = _pin_employee_dataset(
            standalone,
            memory,
            catalog,
            follow,
            today=today,
            headcount_dataset_id=headcount_dataset_id,
            headcount_unavailable_reason=headcount_unavailable_reason,
            reporting_currency_code=reporting_currency_code,
        )
        if pinned is not None:
            return pinned
        if standalone.metric_id == "employee_count" and standalone.action in {"answer", "clarify", "unsupported"}:
            return standalone
    names = {table.dataset_name for table in catalog.tables}
    if memory.dataset_name and memory.dataset_name not in names:
        return QuestionUnderstanding(action="defer")
    delta = parse_follow_up(follow, today=today)
    if not delta.recognized:
        return QuestionUnderstanding(action="defer")
    if delta.ambiguous:
        metric = memory.metric_id if memory.metric_id in _MEMORY_METRICS else None
        return _clarify(delta.ambiguous, options=delta.options, metric_id=metric)  # type: ignore[arg-type]
    if delta.project_reference and "project" not in delta.add_group and delta.new_metric is None:
        project_choice = _project_interpretations(memory, catalog)
        if project_choice is not None:
            return project_choice
        delta.add_group = tuple(dict.fromkeys((*delta.add_group, "project")))
    shape = _shape_from_memory(memory)
    _apply_follow_up_delta(shape, delta)
    hint = (memory.dataset_name or "").replace("_", " ")
    decided = _decide(
        f"{hint} {follow}".strip(),
        shape,
        discover_metrics(catalog),
        None,
        headcount_dataset_id=headcount_dataset_id,
        headcount_unavailable_reason=headcount_unavailable_reason,
    )
    result = _apply_reporting(decided, shape, reporting_currency_code, follow)
    if result.action != "answer":
        return result
    from relay.fx.valuation import detect_explicit_purpose

    explicit = detect_explicit_purpose(follow)
    purpose = explicit or memory.valuation_purpose
    if purpose is None and result.spot_amount is not None:
        purpose = "informational"
    return replace(result, valuation_purpose=purpose)


_COMPLETE_EMPLOYEE = re.compile(
    r"^(?:and |also |then |now )?(?:break (?:that|it) down|by |per |show it|now show|"
    r"the (?:highest|lowest)|only |what about|how about|same for)\b",
    re.IGNORECASE,
)


def _complete_employee_question(question: str) -> bool:
    """A headcount question that states its own metric, not an elliptical modifier."""

    text = question.strip()
    if not text or _COMPLETE_EMPLOYEE.search(text):
        return False
    return _EMPLOYEE_CUE.search(text) is not None


def _pin_employee_dataset(
    standalone: QuestionUnderstanding,
    memory: StructuredMemory,
    catalog: WorkspaceCatalog,
    follow: str,
    *,
    today: date,
    headcount_dataset_id: UUID | None,
    headcount_unavailable_reason: str | None,
    reporting_currency_code: str | None,
) -> QuestionUnderstanding | None:
    """Keep the roster from the previous turn when this question is the same headcount metric."""

    if standalone.metric_id != "employee_count":
        return None
    remembered = (memory.dataset_name or "").strip()
    if standalone.action == "answer":
        primary = standalone.primary
        if primary is None:
            return None
        if not remembered or primary.table.dataset_name == remembered:
            return standalone
        narrowed = _dataset_catalog(catalog, remembered)
        if narrowed is None:
            return standalone
        again = understand_question(
            follow,
            narrowed,
            today=today,
            headcount_dataset_id=headcount_dataset_id,
            headcount_unavailable_reason=headcount_unavailable_reason,
            reporting_currency_code=reporting_currency_code,
        )
        if again.action == "answer" and again.metric_id == "employee_count":
            return again
        return standalone
    if standalone.action == "clarify" and remembered:
        narrowed = _dataset_catalog(catalog, remembered)
        if narrowed is None:
            return None
        again = understand_question(
            follow,
            narrowed,
            today=today,
            headcount_dataset_id=headcount_dataset_id,
            headcount_unavailable_reason=headcount_unavailable_reason,
            reporting_currency_code=reporting_currency_code,
        )
        if again.action == "answer" and again.metric_id == "employee_count":
            return again
    return None


def _dataset_catalog(catalog: WorkspaceCatalog, dataset_name: str) -> WorkspaceCatalog | None:
    tables = tuple(table for table in catalog.tables if table.dataset_name == dataset_name)
    if not tables:
        return None
    return WorkspaceCatalog(
        tables=tables,
        relationships=catalog.relationships,
        dataset_statuses=catalog.dataset_statuses,
        workspace_headcount=catalog.workspace_headcount,
    )


def _shape_from_memory(memory: StructuredMemory) -> _Shape:
    shape = _Shape(
        filters=[ParsedFilter(item.kind, item.operator, item.value, None) for item in memory.filters]
    )
    if memory.metric_id in _MEMORY_METRICS:
        shape.metric_id = memory.metric_id  # type: ignore[assignment]
    if memory.secondary_metric_id in _MEMORY_METRICS:
        shape.secondary_id = memory.secondary_metric_id  # type: ignore[assignment]
    shape.comparison = memory.comparison and shape.secondary_id is not None
    shape.grain = memory.grain
    shape.period_start = memory.period_start
    shape.period_end = memory.period_end
    shape.period_label = memory.period_label
    shape.group_by = tuple(item for item in memory.group_by if item in {"department", "vendor", "period", "project"})
    shape.aggregation = memory.aggregation
    shape.budget_stem = memory.budget_stem
    shape.time_requested = bool(memory.grain or memory.period_start or memory.period_label)
    shape.reporting_currency = memory.reporting_currency
    shape.conversion_mode = memory.conversion_mode if memory.conversion_mode in {"historical", "current"} else None
    shape.reporting_origin = "user" if memory.reporting_currency else None
    shape.result_limit = memory.result_limit
    return shape


def _apply_follow_up_delta(shape: _Shape, delta: FollowUpDelta) -> None:
    if delta.new_metric in _MEMORY_METRICS:
        shape.metric_id = delta.new_metric  # type: ignore[assignment]
        shape.comparison = False
        shape.secondary_id = None
        shape.budget_stem = None
        shape.extreme = None
        if delta.new_metric == "project_expenditure" and not delta.replace_period:
            shape.period_start = None
            shape.period_end = None
            shape.period_label = None
            shape.grain = None
            shape.time_requested = False
    if delta.secondary_metric in _MEMORY_METRICS:
        shape.secondary_id = delta.secondary_metric  # type: ignore[assignment]
        shape.comparison = True
    if delta.budget_stem:
        shape.metric_id = "department_budget"
        shape.budget_stem = delta.budget_stem
    if delta.grain:
        shape.grain = delta.grain
        shape.time_requested = True
        if shape.aggregation == "rows":
            shape.aggregation = "sum"
    if delta.replace_period:
        shape.period_start = delta.period_start
        shape.period_end = delta.period_end
        shape.period_label = delta.period_label
        shape.time_requested = True
        shape.focus_quarter = None
    if delta.explain:
        shape.explain = True
    if delta.replace_group is not None:
        shape.group_by = delta.replace_group
    elif delta.add_group:
        shape.group_by = tuple(dict.fromkeys((*shape.group_by, *delta.add_group)))
    if delta.result_limit:
        shape.result_limit = delta.result_limit
        shape.extreme = None
    elif delta.extreme:
        shape.extreme = delta.extreme
    if delta.reporting_currency:
        shape.reporting_currency = delta.reporting_currency
        shape.reporting_origin = "user"
        shape.conversion_mode = shape.conversion_mode or "historical"
    filters = list(shape.filters or [])
    for kind, operator, value in delta.filters:
        filters = [item for item in filters if item.kind != kind]
        filters.append(ParsedFilter(kind, operator, value, None))
    if delta.compare_department:
        names: list[str] = []
        for item in filters:
            if item.kind == "department":
                names.extend(part for part in item.value.split("|") if part)
        if delta.compare_department not in names:
            names.append(delta.compare_department)
        filters = [item for item in filters if item.kind != "department"]
        filters.append(
            ParsedFilter("department", "in" if len(names) > 1 else "eq", "|".join(names), None)
        )
        shape.group_by = tuple(dict.fromkeys((*shape.group_by, "department")))
    shape.filters = filters


_LABELS = {
    "transaction_expenditure": "transaction expenditure",
    "operating_expenses": "operating expenses",
    "project_expenditure": "project expenditure",
    "department_budget": "department budget",
    "invoice_total": "invoice total",
    "payment": "payment",
    "employee_count": "employee count",
    "project_count": "project count",
}


def _budget_stem(question: str) -> str | None:
    quarterly = re.search(r"\bquarterly\b|\bquarters?\b", question, re.IGNORECASE) is not None
    annual = re.search(r"\bannual\b|\bapproved\s+budget\b", question, re.IGNORECASE) is not None
    if quarterly and annual:
        return None
    if quarterly:
        return "quarterly_allocation"
    if annual:
        return "annual_approved_budget"
    return None


def _label(metric_id: str | None) -> str:
    if metric_id is None:
        return "that metric"
    return _LABELS.get(metric_id, metric_id.replace("_", " "))


def _clarify(
    message: str,
    options: Sequence[str] = (),
    metric_id: MetricId | None = None,
) -> QuestionUnderstanding:
    return QuestionUnderstanding(
        action="clarify",
        metric_id=metric_id,
        metric_label=_label(metric_id) if metric_id else None,
        message=message,
        options=tuple(options)[:8],
    )


def _unsupported(message: str, metric_id: MetricId | None = None) -> QuestionUnderstanding:
    return QuestionUnderstanding(
        action="unsupported",
        metric_id=metric_id,
        metric_label=_label(metric_id) if metric_id else None,
        message=message,
    )


def _split_choice(question: str) -> tuple[str, str | None]:
    if _CLARIFICATION in question:
        original, _, choice = question.partition(_CLARIFICATION)
        return original.strip(), choice.strip()
    if question.strip().lower() in _CHOICES:
        return question, question.strip()
    return question, None


def _stem(column: CatalogColumn) -> tuple[str, str | None]:
    name = column.source_name.strip().lower()
    stem, separator, suffix = name.rpartition("_")
    if separator and suffix.upper() in CURRENCY_CODES:
        return stem, suffix.upper()
    return name, None


def _role_columns(table: CatalogTable, roles: frozenset[str]) -> list[CatalogColumn]:
    return [column for column in table.columns if column.semantic_role in roles]


def _project_column(table: CatalogTable) -> CatalogColumn | None:
    """Project key on this table only. A same-named column on another dataset is not a join."""

    identifier = _named_dimension(table, "project_id", {"project_id"})
    if identifier is not None:
        return identifier
    return _named_dimension(table, "project_name", {"project_name", "project"})


def _table_named(catalog: WorkspaceCatalog, name: str | None) -> CatalogTable | None:
    if not name:
        return None
    for table in catalog.tables:
        if table.dataset_name == name:
            return table
    return None


def _project_interpretations(
    memory: StructuredMemory,
    catalog: WorkspaceCatalog,
) -> QuestionUnderstanding | None:
    """Clarify project wording only when more than one executable interpretation exists.

    Grouping uses the project identifier on the current dataset. It does not join
    the project register. When that column is missing, the project-register total
    is offered only if that metric itself can be queried.
    """

    table = _table_named(catalog, memory.dataset_name)
    has_key = table is not None and _project_column(table) is not None
    has_register = bool(discover_metrics(catalog).by_metric.get("project_expenditure"))
    year = memory.period_label or "the current period"
    metric = _label(memory.metric_id)
    dataset = (memory.dataset_name or "the current dataset").replace("_", " ")
    metric_id: MetricId | None = memory.metric_id if memory.metric_id in _MEMORY_METRICS else None
    if has_key and has_register:
        return _clarify(
            (
                f"The previous filter was {year}. Those projects can mean the project identifier already stored on "
                f"{dataset}, grouped without a join, or the project register expenditure totals. "
                "There is no approved join between those datasets."
            ),
            options=(
                f"Group {year} {metric} by project",
                "Show project expenditure",
            ),
            metric_id=metric_id,
        )
    if has_key:
        return None
    if has_register:
        return _clarify(
            (
                f"{dataset.capitalize()} has no project identifier, and there is no approved join to a project register. "
                "I can show project register expenditure instead."
            ),
            options=("Show project expenditure",),
            metric_id="project_expenditure",
        )
    return _unsupported(
        "This dataset has no project identifier, and there is no approved join to a project register. "
        "I can't group these records by project.",
        metric_id=metric_id,
    )


def _named_dimension(table: CatalogTable, role: str | None, names: set[str]) -> CatalogColumn | None:
    found: dict[UUID, CatalogColumn] = {}
    for column in table.columns:
        if role is not None and column.semantic_role == role:
            found[column.id] = column
        elif column.source_name.lower() in names:
            found[column.id] = column
    if len(found) == 1:
        return next(iter(found.values()))
    return None


def _one_currency(table: CatalogTable) -> CatalogColumn | None:
    columns = table.currency_columns()
    if len(columns) == 1:
        return columns[0]
    return None


def _looks_like_employees(table: CatalogTable) -> bool:
    """A headcount roster. An employee id on a training or review table is not one."""

    if _is_project_table(table) or _department_dimension(table):
        return False
    names = {column.source_name.lower() for column in table.columns}
    if table.suggested_domain == "employees":
        return bool(names & {"department", "employee_name", "first_name", "staff_name"})
    return "employee_ref" in names and "department" in names


def _person_identity(table: CatalogTable) -> bool:
    folded = {
        re.sub(r"[^a-z0-9]", "", column.source_name.lower())
        for column in table.columns
    }
    return bool(folded & {"employeeid", "employeeref", "staffid", "personid", "employeename", "firstname", "staffname"})


def _department_dimension(table: CatalogTable) -> bool:
    """A department list. A stored headcount column here is not a person roster."""

    names = {column.source_name.lower() for column in table.columns}
    if not (names & {"department", "department_name", "dept"}):
        return False
    if _person_identity(table):
        return False
    if any(column.semantic_role == "hire_date" for column in table.columns):
        return False
    return True


_STORED_HEADCOUNT_REQUEST = re.compile(
    r"\b(?:planned|budgeted|recorded|stored|baseline|allocated|approved)\s+headcounts?\b"
    r"|\bheadcounts?\s+(?:column|figure|field|values?)\b",
    re.IGNORECASE,
)


def _stored_headcount_column(table: CatalogTable) -> CatalogColumn | None:
    if not _department_dimension(table):
        return None
    found = [
        column
        for column in table.columns
        if column.is_numeric
        and re.sub(r"[^a-z0-9]", "", column.source_name.lower())
        in {"headcount", "employeecount", "staffcount", "peoplecount"}
    ]
    if len(found) == 1:
        return found[0]
    return None


def _employee_population(question: str, bindings: tuple[MetricBinding, ...]) -> tuple[MetricBinding, ...]:
    """Count people on a roster. A department headcount column is a different measure."""

    stored = tuple(item for item in bindings if item.measure_stem == "stored_headcount")
    rosters = tuple(item for item in bindings if item.measure_stem != "stored_headcount")
    if _STORED_HEADCOUNT_REQUEST.search(question) and stored:
        return stored
    if rosters:
        return rosters
    return stored or bindings


def _calculation_note(understanding: QuestionUnderstanding, binding: MetricBinding) -> str:
    """State the metric math in the answer. This does not add a number the SQL result did not return."""

    parts: list[str] = []
    if understanding.aggregation == "count":
        column = understanding.distinct_column or (
            _identity_column(binding.table) if understanding.metric_id == "employee_count" else None
        )
        if column is not None:
            parts.append(f"COUNT(DISTINCT {column.source_name})")
        else:
            parts.append("count of matching records")
    elif understanding.aggregation == "max" and binding.measure is not None:
        parts.append(f"maximum of {binding.measure.source_name}")
    elif understanding.aggregation == "sum" and binding.measure is not None:
        parts.append(f"sum of {binding.measure.source_name}")
    elif understanding.aggregation == "rows":
        parts.append("listed records, not a sum")
    if binding.date_column is not None:
        parts.append(f"date dimension {binding.date_column.source_name}")
    elif binding.period_year is not None:
        names = binding.period_year.source_name
        if understanding.grain == "quarter" and binding.period_quarter is not None:
            names = f"{binding.period_year.source_name} and {binding.period_quarter.source_name}"
        parts.append(f"period columns {names}")
    if understanding.grain:
        parts.append(f"grouped by {understanding.grain}")
    if not parts:
        return ""
    return " Calculation: " + "; ".join(parts) + "."


def _is_project_table(table: CatalogTable) -> bool:
    if table.suggested_domain == "projects":
        return True
    blob = f"{table.dataset_name} {table.name}".lower()
    if "project" in blob:
        return True
    return any(
        column.semantic_role == "project_name" or column.source_name.lower() == "project_name"
        for column in table.columns
    )


def _period_columns(table: CatalogTable) -> tuple[CatalogColumn | None, CatalogColumn | None]:
    year = next((column for column in table.columns if column.source_name.lower() == "fiscal_year"), None)
    quarter = next((column for column in table.columns if column.source_name.lower() == "fiscal_quarter"), None)
    return year, quarter


def _bindings_for_table(table: CatalogTable) -> list[MetricBinding]:
    found: list[MetricBinding] = []
    year, quarter = _period_columns(table)
    currency = _one_currency(table)
    dates = _role_columns(table, _EXPENDITURE_DATES)
    amounts = [
        column
        for column in table.columns
        if column.semantic_role == "amount"
        and "reporting" not in column.source_name.lower()
        and _stem(column)[0] not in _OPERATING_HEADERS | _BUDGET_HEADERS | _FORECAST_HEADERS | _ACTUAL_HEADERS
    ]
    if len(amounts) == 1 and dates:
        found.append(
            MetricBinding(
                "transaction_expenditure",
                "transaction expenditure",
                table,
                amounts[0],
                dates[0] if len(dates) == 1 else None,
                year,
                quarter,
                currency,
                None,
            )
        )
    for column in table.columns:
        stem, fixed = _stem(column)
        if stem in _OPERATING_HEADERS:
            found.append(
                MetricBinding(
                    "operating_expenses",
                    "operating expenses",
                    table,
                    column,
                    None,
                    year,
                    quarter,
                    None,
                    fixed,
                    stem,
                    "source_column" if fixed else None,
                )
            )
        elif stem in _ACTUAL_HEADERS and _is_project_table(table) and not dates:
            found.append(
                MetricBinding(
                    "project_expenditure",
                    "project expenditure",
                    table,
                    column,
                    None,
                    None,
                    None,
                    currency,
                    fixed,
                    stem,
                )
            )
        elif stem in _BUDGET_HEADERS and not _is_project_table(table):
            meta_currency = None if currency is not None or fixed else table.dataset_currency_code
            found.append(
                MetricBinding(
                    "department_budget",
                    "department budget",
                    table,
                    column,
                    None,
                    year,
                    quarter,
                    currency,
                    fixed or meta_currency,
                    stem,
                    ("source_column" if fixed else "dataset_metadata") if (fixed or meta_currency) else None,
                )
            )
    invoice_dates = _role_columns(table, frozenset({"invoice_date"}))
    if len(invoice_dates) == 1:
        measure = _preferred_amount(table)
        if measure is not None:
            found.append(
                MetricBinding(
                    "invoice_total",
                    "invoice total",
                    table,
                    measure,
                    invoice_dates[0],
                    None,
                    None,
                    currency,
                    None,
                )
            )
    payment_dates = _role_columns(table, frozenset({"payment_date"}))
    if len(payment_dates) == 1:
        measure = _preferred_amount(table)
        if measure is not None:
            found.append(
                MetricBinding(
                    "payment",
                    "payment",
                    table,
                    measure,
                    payment_dates[0],
                    None,
                    None,
                    currency,
                    None,
                )
            )
    hired = _role_columns(table, frozenset({"hire_date"}))
    if len(hired) == 1 and not _is_project_table(table) and not _department_dimension(table):
        found.append(
            MetricBinding("employee_count", "employee count", table, None, hired[0], None, None, None, None)
        )
    elif _looks_like_employees(table):
        # Headcount does not need a hire date. Joining trends still do, and that
        # refusal happens later when the question asks for time.
        found.append(MetricBinding("employee_count", "employee count", table, None, None, None, None, None, None))
    stored_headcount = _stored_headcount_column(table)
    if stored_headcount is not None:
        found.append(
            MetricBinding(
                "employee_count",
                "employee count",
                table,
                stored_headcount,
                None,
                None,
                None,
                None,
                None,
                "stored_headcount",
            )
        )
    started = _role_columns(table, frozenset({"project_start_date"}))
    ended = _role_columns(table, frozenset({"project_end_date"}))
    if len(started) == 1 and not ended:
        found.append(
            MetricBinding("project_count", "project count", table, None, started[0], None, None, None, None)
        )
    elif len(started) == 1 and len(ended) == 1:
        found.append(MetricBinding("project_count", "project count", table, None, None, None, None, None, None))
    return found


def _preferred_amount(table: CatalogTable) -> CatalogColumn | None:
    amounts = [
        column
        for column in table.columns
        if column.is_numeric and _stem(column)[0] not in {"tax", "balance_due", "amount_paid", "budget_utilization_pct"}
        and "reporting" not in column.source_name.lower()
        and (
            column.semantic_role == "amount"
            or _stem(column)[0] in {"total_amount", "amount", "invoice_amount"}
        )
    ]
    exact = [column for column in amounts if column.source_name.lower() == "total_amount"]
    if len(exact) == 1:
        return exact[0]
    plain = [column for column in amounts if column.source_name.lower() == "amount"]
    if len(plain) == 1:
        return plain[0]
    if len(amounts) == 1:
        return amounts[0]
    return None


def _period_capable(bindings: Sequence[MetricBinding], shape: _Shape) -> bool:
    if not bindings:
        return False
    if not shape.time_requested:
        return True
    return any(item.date_column is not None or item.period_year is not None for item in bindings)


def _named_bindings(question: str, bindings: Sequence[MetricBinding]) -> tuple[MetricBinding, ...]:
    haystack = f" {question.lower()} "
    return tuple(
        binding
        for binding in bindings
        if f" {binding.dataset_label.lower()} " in haystack
        or f" {binding.table.dataset_name.lower()} " in haystack
        or f" in {binding.table.dataset_name.lower()}" in haystack
        or f" from {binding.table.dataset_name.lower()}" in haystack
    )


def _limit_named(question: str, bindings: Sequence[MetricBinding]) -> tuple[MetricBinding, ...]:
    named = _named_bindings(question, bindings)
    return named if named else tuple(bindings)


def _prefer(bindings: Sequence[MetricBinding], stem: str | None) -> tuple[MetricBinding, ...]:
    pool = tuple(bindings)
    if stem == "annual_approved_budget":
        annual = tuple(item for item in pool if item.measure_stem in _ANNUAL_BUDGETS)
        return annual or pool
    if stem:
        chosen = tuple(item for item in pool if item.measure_stem == stem)
        return chosen or pool
    return pool


def _year_or_grain_words(question: str) -> bool:
    return re.search(r"\b(?:quarter|month|year|daily|q[1-4]|19\d{2}|20\d{2})\b", question, re.IGNORECASE) is not None


def _quarter_bounds(year: int, quarter: int) -> tuple[date, date]:
    start_month = (quarter - 1) * 3 + 1
    end_month = start_month + 2
    last_day = calendar.monthrange(year, end_month)[1]
    return date(year, start_month, 1), date(year, end_month, last_day)


def _previous_quarter(today: date) -> tuple[date, date, str]:
    current = (today.month - 1) // 3 + 1
    if current == 1:
        year, quarter = today.year - 1, 4
    else:
        year, quarter = today.year, current - 1
    start, end = _quarter_bounds(year, quarter)
    return start, end, f"Q{quarter} {year}"


def _filter_value(item: ParsedFilter) -> str | int | float:
    if item.kind == "amount":
        return float(item.value) if "." in item.value else int(item.value)
    if item.kind == "fiscal_year":
        return int(item.value)
    return item.value


def _intent_text(understanding: QuestionUnderstanding, binding: MetricBinding, side: str | None) -> str:
    grain = f" by {understanding.grain}" if understanding.grain else ""
    period = f" for {understanding.period_label}" if understanding.period_label else ""
    prefix = "Compare " if side else ""
    return f"{prefix}{binding.label}{grain}{period} from {binding.dataset_label}"[:500]


def _row_columns(binding: MetricBinding) -> list[tuple[CatalogColumn, str]]:
    columns: list[tuple[CatalogColumn, str]] = []
    seen: set[UUID] = set()

    def add(column: CatalogColumn | None, alias: str) -> None:
        if column is None or column.id in seen:
            return
        seen.add(column.id)
        columns.append((column, alias))

    add(binding.date_column, "period")
    add(_named_dimension(binding.table, "department", {"department", "department_name", "dept"}), "department")
    add(_named_dimension(binding.table, "vendor_name", {"vendor_name", "vendor", "supplier_name"}), "vendor")
    add(binding.measure, "amount")
    add(binding.currency_column, "currency_code")
    add(_named_dimension(binding.table, None, {"payment_status"}), "payment_status")
    return columns


def _money(value: object) -> str | None:
    number = _number(value)
    if number is None:
        return None
    return format(number.quantize(Decimal("0.01")), "f")


def _currency_of(row: Mapping[str, object], binding: MetricBinding) -> str:
    raw = row.get("currency_code")
    if raw is not None and str(raw).strip():
        return str(raw).strip().upper()
    if binding.fixed_currency:
        return binding.fixed_currency
    return "Not recorded"


def _period_of(row: Mapping[str, object]) -> str:
    period = row.get("period")
    if period is not None and str(period).strip():
        return str(period).strip()
    year = row.get("period_year")
    quarter = row.get("period_quarter")
    if year is not None and quarter is not None:
        return f"{year} {quarter}".strip()
    if year is not None:
        return str(year)
    return ""


def _group_of(row: Mapping[str, object]) -> str:
    parts = []
    for key in ("department", "vendor", "project", "payment_status"):
        value = row.get(key)
        if value is not None and str(value).strip():
            parts.append(str(value).strip())
    return " ".join(parts)


def _plain_filters(understanding: QuestionUnderstanding) -> str:
    parts: list[str] = []
    for item in understanding.filters:
        if item.kind == "period":
            continue
        if item.kind == "department":
            word = "excluding" if item.operator == "neq" else "for"
            parts.append(f"{word} {item.value}")
        elif item.kind == "vendor":
            parts.append(f"vendor {item.value}")
        elif item.kind == "amount":
            word = {"gt": "above", "gte": "at least", "lt": "below", "lte": "at most"}.get(item.operator, item.operator)
            parts.append(f"{word} {item.value}")
        elif item.kind == "currency":
            parts.append(item.value)
        elif item.kind == "status":
            parts.append(item.value.lower())
    if understanding.period_label:
        parts.append(understanding.period_label)
    if not parts:
        return ""
    return " " + ", ".join(parts)


def _summary_answer(
    understanding: QuestionUnderstanding,
    binding: MetricBinding,
    result: ExecutionResult,
) -> str:
    filters = _plain_filters(understanding)
    source = f"{binding.dataset_label} version {binding.table.version_number}"
    if result.matched_record_count == 0:
        return f"No {binding.label} records matched{filters}. Source: {source}."
    if understanding.aggregation == "rows":
        noun = "record" if result.matched_record_count == 1 else "records"
        missing = _missing_currency_sentence(binding)
        return (
            f"There are {result.matched_record_count} {binding.label} {noun}{filters}. "
            f"They are listed below and were not summed.{missing} Source: {source}."
        )
    if understanding.aggregation == "count":
        lines = []
        for row in result.rows:
            label = _period_of(row) or _group_of(row) or "total"
            lines.append(f"{label}: {row.get('record_count')}")
        detail = "; ".join(lines) if lines else "no groups"
        note = _calculation_note(understanding, binding)
        return f"{binding.label.capitalize()}{filters}: {detail}.{note} Source: {source}."
    currency_filters = [item for item in understanding.filters if item.kind == "currency"]
    if (
        len(currency_filters) == 1
        and not understanding.group_by
        and understanding.grain is None
        and not understanding.extreme
        and len(result.rows) == 1
    ):
        amount = _money(result.rows[0].get("total_amount"))
        if amount is not None:
            code = currency_filters[0].value.upper()
            formatted = f"{Decimal(amount):,.2f}"
            if understanding.period_label:
                lead = f"In {understanding.period_label}, {binding.label} recorded in {code} was {code} {formatted}."
            else:
                lead = f"{binding.label.capitalize()} recorded in {code} was {code} {formatted}."
            return f"{lead} Source: {source}."
    rendered = _amount_lines(binding, result)
    qualifier = " Currencies were not combined." if binding.currency_column is not None and not any(
        item.kind == "currency" for item in understanding.filters
    ) else ""
    calculation = _calculation_note(understanding, binding)
    fixed = ""
    if binding.fixed_currency and binding.fixed_currency_origin == "dataset_metadata":
        fixed = (
            f" Figures are in {binding.fixed_currency} as recorded in dataset metadata "
            "supplied for this dataset, not in a source column, and were not converted."
        )
    elif binding.fixed_currency:
        fixed = f" Figures are in {binding.fixed_currency} as recorded on the source column, not converted."
    missing_currency = _missing_currency_sentence(binding)
    explanation = ""
    if understanding.focus_quarter:
        from relay.structured.query.explain import explain_quarter_change

        change = explain_quarter_change(result.rows, understanding.focus_quarter)
        if change:
            explanation = f" {change}"
    elif understanding.explain:
        explanation = " These records show the figures for the same metric and period. They do not establish a cause."
    return (
        f"{binding.label.capitalize()}{filters}: {rendered}.{qualifier}{fixed}{missing_currency}"
        f"{calculation}{explanation} Source: {source}."
    )


def _missing_currency_sentence(binding: MetricBinding) -> str:
    if binding.currency_column is None and binding.fixed_currency is None and binding.metric_id in {
        "project_expenditure",
        "department_budget",
    }:
        return " No currency is recorded on this dataset, and none was inferred."
    return ""


def _amount_lines(binding: MetricBinding, result: ExecutionResult) -> str:
    lines: list[str] = []
    for row in result.rows:
        amount = _money(row.get("total_amount"))
        if amount is None:
            continue
        bits = [bit for bit in (_period_of(row), _group_of(row), _currency_of(row, binding)) if bit and bit != "Not recorded"]
        if not bits and binding.fixed_currency:
            bits.append(binding.fixed_currency)
        prefix = " ".join(bits)
        lines.append(f"{prefix} {amount}".strip())
    if not lines:
        return "no numeric total was returned"
    return "; ".join(lines[:24])


def _extreme_answer(
    understanding: QuestionUnderstanding,
    binding: MetricBinding,
    result: ExecutionResult,
) -> tuple[str, list[dict[str, object]], list[ResultColumnView]]:
    return _ranked(understanding, binding, result, per_period=False)


def _winners_answer(
    understanding: QuestionUnderstanding,
    binding: MetricBinding,
    result: ExecutionResult,
) -> tuple[str, list[dict[str, object]], list[ResultColumnView]]:
    return _ranked(understanding, binding, result, per_period=True)


def _currency_relevant(understanding: QuestionUnderstanding, binding: MetricBinding) -> bool:
    """Counts and other non-monetary measures are not split or excused by currency."""

    if understanding.aggregation == "count":
        return False
    return binding.measure is not None or binding.currency_column is not None or bool(binding.fixed_currency)


def _ranked(
    understanding: QuestionUnderstanding,
    binding: MetricBinding,
    result: ExecutionResult,
    *,
    per_period: bool,
) -> tuple[str, list[dict[str, object]], list[ResultColumnView]]:
    relevant = _currency_relevant(understanding, binding)
    buckets: dict[str, list[Mapping[str, object]]] = {}
    if relevant:
        for row in result.rows:
            buckets.setdefault(_currency_of(row, binding), []).append(row)
    else:
        buckets[""] = list(result.rows)
    sentences: list[str] = []
    winner_rows: list[dict[str, object]] = []
    direction = understanding.extreme or "max"
    for currency in sorted(buckets, key=lambda item: (item == "Not recorded", item)):
        rows = buckets[currency]
        shown = currency if relevant else None
        if per_period:
            periods: dict[str, list[Mapping[str, object]]] = {}
            for row in rows:
                periods.setdefault(_period_of(row) or "unlabeled period", []).append(row)
            for period in sorted(periods):
                sentence, picked = _pick(understanding, periods[period], shown, period, direction)
                sentences.append(sentence)
                winner_rows.extend(picked)
        else:
            sentence, picked = _pick(understanding, rows, shown, "", direction)
            if understanding.period_label and " at " in sentence:
                sentence = sentence.replace(" at ", f" in {understanding.period_label} at ", 1)
            sentences.append(sentence)
            winner_rows.extend(picked)
    source = f"{binding.dataset_label} version {binding.table.version_number}"
    answer = " ".join(sentences) + f" Source: {source}."
    if relevant:
        answer += " Currencies were not combined."
        if any(currency == "Not recorded" for currency in buckets):
            answer += " No currency is recorded on this dataset, and none was inferred."
    columns = [
        ResultColumnView(key="metric", label="Metric", data_type="string"),
        ResultColumnView(key="currency", label="Currency", data_type="string"),
        ResultColumnView(key="period", label="Period", data_type="string"),
        ResultColumnView(key="group", label="Group", data_type="string"),
        ResultColumnView(key="amount", label="Amount", data_type="decimal", is_aggregation=True),
    ]
    if not relevant:
        columns = [item for item in columns if item.key != "currency"]
        for row in winner_rows:
            row.pop("currency", None)
    if not understanding.period_label and not any(str(row.get("period") or "").strip() for row in winner_rows):
        columns = [item for item in columns if item.key != "period"]
        for row in winner_rows:
            row.pop("period", None)
    return answer, winner_rows, columns


def _measure_key(rows: Sequence[Mapping[str, object]]) -> str | None:
    """The aggregated number in these rows. A count column counts even when amount is absent."""

    keys = list(dict.fromkeys(key for row in rows for key in row))

    def preference(key: str) -> int:
        lowered = key.lower()
        if lowered in {"total_amount", "amount", "sum"} or lowered.endswith("_amount"):
            return 0
        if lowered in {"record_count", "count"} or lowered.endswith("_count"):
            return 1
        return 5

    numeric = [key for key in keys if any(_number(row.get(key)) is not None for row in rows)]
    pool = numeric or [key for key in keys if preference(key) < 5]
    if not pool:
        return None
    return min(
        pool,
        key=lambda key: (
            preference(key),
            -sum(_number(row.get(key)) is not None for row in rows),
        ),
    )


def _pick(
    understanding: QuestionUnderstanding,
    rows: Sequence[Mapping[str, object]],
    currency: str | None,
    period: str,
    direction: str,
) -> tuple[str, list[dict[str, object]]]:
    measure = _measure_key(rows)
    prepared = []
    missing: list[str] = []
    for row in rows:
        label = _group_of(row) or _period_of(row) or "total"
        value = row.get(measure) if measure is not None else None
        if _number(value) is None and label != "total":
            missing.append(label)
        prepared.append({"group": label, "total_amount": value})
    metric = understanding.metric_label or "value"
    if direction == "max":
        question = f"Which group had the highest {metric}?"
    else:
        question = f"Which group had the lowest {metric}?"
    found = resolve_grouped_extreme(question, prepared, sources=())
    amount = found.rendered if found is not None else None
    if currency and amount is not None:
        amount = _money(amount) or amount
    names = found.labels if found is not None else ()
    where = f" in {period}" if period else ""
    phrase = f"{currency} {metric}" if currency else metric
    adjective = "highest" if direction == "max" else "lowest"
    if not names:
        if found is not None and "no numeric" in found.sentence:
            sentence = (
                f"The grouped results have no numeric {phrase}{where}, so the {adjective} value cannot be identified."
            )
        else:
            sentence = f"No {phrase} winner{where}."
    elif len(names) == 1:
        sentence = f"{names[0]} had the {adjective} {phrase}{where} at {amount}."
    else:
        sentence = f"{_join_names(names)} are tied for the {adjective} {phrase}{where} at {amount}."
    recorded_missing = list(dict.fromkeys(label for label in missing if label not in names))
    if names and recorded_missing:
        absent = _join_names(recorded_missing)
        verb = "was" if len(recorded_missing) == 1 else "were"
        sentence += f" {absent} had no recorded {metric} and {verb} not ranked."
    picked = [
        {
            "metric": understanding.metric_label,
            "currency": currency or "",
            "period": period or _period_of(row),
            "group": name,
            "amount": amount,
        }
        for name in names
        for row in rows[:1]
    ]
    return sentence, picked


def _comparison_text(
    left: MetricBinding,
    right: MetricBinding,
    left_result: ExecutionResult,
    right_result: ExecutionResult,
) -> str:
    left_text = _amount_lines(left, left_result)
    right_text = _amount_lines(right, right_result)
    notes = [
        f"{left.label.capitalize()} ({left.dataset_label} version {left.table.version_number}): {left_text}.",
        f"{right.label.capitalize()} ({right.dataset_label} version {right.table.version_number}): {right_text}.",
        "These are different metrics. The figures were not subtracted, and no currency was converted or inferred. "
        "The totals cover each source's recorded rows and were not limited to one shared period.",
    ]
    if left.fixed_currency:
        notes.append(f"{left.label.capitalize()} are denominated in {left.fixed_currency} on the source column.")
    if left.currency_column is None and left.fixed_currency is None:
        notes.append(f"The {left.dataset_label} does not record a currency.")
    if right.currency_column is not None:
        notes.append(f"{right.label.capitalize()} is shown separately for each recorded currency.")
    return " ".join(notes)


def _tagged_rows(binding: MetricBinding, result: ExecutionResult) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for row in result.rows:
        amount = _money(row.get("total_amount"))
        if amount is None and row.get("record_count") is None:
            continue
        rows.append(
            {
                "metric": binding.label,
                "period": _period_of(row),
                "group": _group_of(row),
                "currency": _currency_of(row, binding),
                "amount": amount if amount is not None else row.get("record_count"),
            }
        )
    return rows


def _comparison_warnings(left: MetricBinding, right: MetricBinding) -> list[str]:
    warnings: list[str] = []
    if left.currency_column is None and left.fixed_currency is None:
        warnings.append(f"{left.dataset_label} does not record a currency, so no variance was calculated.")
    if left.fixed_currency and right.currency_column is not None:
        warnings.append("Reported amounts were not converted into a single currency.")
    return warnings


def _result_columns(validated: ValidatedPlan) -> list[ResultColumnView]:
    columns: list[ResultColumnView] = []
    for selection in validated.selections:
        data_type = "string" if selection.spec.time_grain else selection.column.inferred_type
        columns.append(
            ResultColumnView(
                key=selection.output_key,
                label=selection.display_label,
                data_type=data_type,
                semantic_role=selection.column.semantic_role,
            )
        )
    for aggregation in validated.aggregations:
        data_type = "integer" if aggregation.spec.function == "count" else "decimal"
        columns.append(
            ResultColumnView(
                key=aggregation.output_key,
                label=aggregation.display_label,
                data_type=data_type,
                semantic_role=aggregation.column.semantic_role if aggregation.column is not None else None,
                is_aggregation=True,
            )
        )
    return columns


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


def _execution(
    started: float,
    timeout_ms: int,
    *,
    limit: int,
    truncated: bool,
    catalog: WorkspaceCatalog,
) -> ExecutionMetadataView:
    return ExecutionMetadataView(
        duration_ms=round((time.perf_counter() - started) * 1000, 2),
        read_only=True,
        statement_timeout_ms=timeout_ms,
        row_limit=limit,
        truncated=truncated,
        dataset_counts=catalog.status_counts(),
    )


def _policy_for(session: Session, workspace_id: UUID):
    from relay.fx.policy import RatePolicy

    if not isinstance(session, Session):
        return RatePolicy()
    from relay.structured.governance import fx_policy_for_workspace

    return fx_policy_for_workspace(session, workspace_id).as_rate_policy()


def _stamp_purpose(understanding: QuestionUnderstanding, question: str) -> QuestionUnderstanding:
    from relay.fx.valuation import detect_explicit_purpose

    if understanding.action != "answer":
        return understanding
    explicit = detect_explicit_purpose(question)
    if explicit is not None:
        return replace(understanding, valuation_purpose=explicit)
    if understanding.spot_amount is not None:
        return replace(understanding, valuation_purpose="informational")
    return understanding


def _message_response(
    question: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
    *,
    status: Literal["clarification_needed", "unsupported"],
    message: str,
    intent: str | None,
    options: Sequence[str] = (),
    validated: ValidatedPlan | None = None,
    valuation: ValuationOutcomeView | None = None,
) -> StructuredQueryResponse:
    return StructuredQueryResponse(
        status=status,
        question=question,
        interpreted_intent=intent,
        answer=message,
        clarification_question=message if status == "clarification_needed" else None,
        clarification_options=list(options),
        datasets_used=_datasets_used(validated) if validated is not None else [],
        columns_used=_columns_used(validated) if validated is not None else [],
        dataset_statuses=_status_views(catalog),
        execution=_execution(started, timeout_ms, limit=0, truncated=False, catalog=catalog),
        grounded_answer=True,
        valuation=valuation,
    )


def _answered(
    question: str,
    catalog: WorkspaceCatalog,
    started: float,
    timeout_ms: int,
    *,
    answer: str,
    intent: str,
    validated: ValidatedPlan,
    result: ExecutionResult,
    rows: list[dict[str, object]],
    columns: list[ResultColumnView],
    plan: StructuredQueryPlan,
    conversion: ConversionProvenanceView | None = None,
    valuation: ValuationOutcomeView | None = None,
) -> StructuredQueryResponse:
    aggregation_views: list[AggregationDetailView] = []
    if len(result.rows) == 1 and validated.aggregations:
        row = result.rows[0]
        for aggregation in validated.aggregations:
            value = row.get(aggregation.output_key)
            aggregation_views.append(
                AggregationDetailView(
                    alias=aggregation.output_key,
                    label=aggregation.display_label,
                    function=aggregation.spec.function,
                    table_id=aggregation.table.id,
                    table_name=aggregation.table.name,
                    column_id=aggregation.column.id if aggregation.column is not None else None,
                    column_name=aggregation.column.source_name if aggregation.column is not None else None,
                    value=value,
                    currency=_single_currency(validated),
                )
            )
    return StructuredQueryResponse(
        status="answered",
        question=question,
        interpreted_intent=intent,
        answer=answer,
        query_plan=plan,
        datasets_used=_datasets_used(validated),
        columns_used=_columns_used(validated),
        applied_filters=list(validated.applied_filters),
        aggregations=aggregation_views,
        columns=columns,
        rows=rows,
        row_count=len(rows),
        matched_record_count=result.matched_record_count,
        total_row_count=result.total_row_count,
        warnings=list(result.warnings),
        dataset_statuses=_status_views(catalog),
        execution=_execution(
            started,
            timeout_ms,
            limit=plan.limit,
            truncated=result.truncated,
            catalog=catalog,
        ),
        grounded_answer=True,
        conversion=conversion,
        valuation=valuation,
    )


def _rate_book(session: Session, workspace_id: UUID) -> RateBook:
    from relay.core.config import get_settings
    from relay.fx.service import DatabaseRateBook
    from relay.structured.governance import fx_policy_for_workspace

    stored = fx_policy_for_workspace(session, workspace_id)
    return DatabaseRateBook(
        session,
        policy=stored.as_rate_policy(),
        allow_refresh=not get_settings().demo_mode,
    )


def _answer_spot(
    question: str,
    catalog: WorkspaceCatalog,
    understanding: QuestionUnderstanding,
    started: float,
    timeout_ms: int,
    session: Session,
    workspace_id: UUID,
    rates: RateBook | None,
    today: date | None,
) -> StructuredQueryResponse:
    from relay.fx.convert import convert_amount
    from relay.fx.valuation import ACCEPTED_OUTCOMES, accept_rate, classify_fx_error
    from relay.structured.query.fx_answer import render_spot_answer, valuation_from_decision

    book = rates if rates is not None else _rate_book(session, workspace_id)
    rules = _policy_for(session, workspace_id)
    purpose = understanding.valuation_purpose or "informational"
    try:
        converted = convert_amount(
            understanding.spot_amount or Decimal("0"),
            understanding.spot_source_currency or "",
            understanding.reporting_currency or "",
            mode="current",
            book=book,
            today=today or date.today(),
            allow_refresh=rates is None,
        )
        decision = accept_rate(
            purpose=purpose,
            policy=rules,
            mode="current",
            rate_type=converted.rate_type,
            provider=converted.provider,
            derived=converted.derived,
            observation_date=converted.observation_date,
            as_of=None,
        )
        if decision.outcome not in ACCEPTED_OUTCOMES:
            raise FxError(decision.outcome, decision.message, decision=decision)
    except FxError as exc:
        decision = getattr(exc, "decision", None) or classify_fx_error(exc, purpose, rules)
        return _message_response(
            question,
            catalog,
            started,
            timeout_ms,
            status="unsupported",
            message=decision.message,
            intent=understanding.metric_label,
            valuation=valuation_from_decision(decision),
        )
    answer = render_spot_answer(
        converted,
        source_amount=understanding.spot_amount or Decimal("0"),
        purpose=purpose,
    )
    provenance = ConversionProvenanceView(
        mode="current",
        target_currency=converted.target_currency,
        provider=converted.provider,
        rate_type=converted.rate_type,
        rounding_policy=converted.rounding_policy,
        observation_start=converted.observation_date,
        observation_end=converted.observation_date,
        used_workspace_default=False,
        original_breakdown=[],
        missing_rate_currencies=[],
        source_row_count=1,
        converted_row_count=1,
        excluded_row_count=0,
        providers=[converted.provider],
        complete=True,
        fallback_used=converted.selection == "fallback",
        selection_policy=converted.selection,
        valuation_purpose=purpose,
        suitability=decision.outcome,
        indicative=True,
        derived=converted.derived,
        direct=not converted.derived,
        suitable_for_purpose=decision.suitable,
    )
    return StructuredQueryResponse(
        status="answered",
        question=question,
        interpreted_intent=understanding.metric_label,
        answer=answer,
        columns=[
            ResultColumnView(key="original_amount", label="Original amount", data_type="decimal"),
            ResultColumnView(key="original_currency", label="Original currency", data_type="string"),
            ResultColumnView(key="converted_amount", label="Converted amount", data_type="decimal", is_aggregation=True),
            ResultColumnView(key="target_currency", label="Target currency", data_type="string"),
            ResultColumnView(key="rate", label="Reference rate", data_type="decimal"),
            ResultColumnView(key="observation_date", label="Rate observation date", data_type="date"),
        ],
        rows=[
            {
                "original_amount": format(converted.original_amount, "f"),
                "original_currency": converted.original_currency,
                "converted_amount": format(converted.converted_amount, "f"),
                "target_currency": converted.target_currency,
                "rate": format(converted.rate, "f"),
                "observation_date": converted.observation_date.isoformat(),
            }
        ],
        row_count=1,
        matched_record_count=1,
        dataset_statuses=_status_views(catalog),
        execution=_execution(started, timeout_ms, limit=1, truncated=False, catalog=catalog),
        grounded_answer=True,
        conversion=provenance,
        valuation=valuation_from_decision(decision),
    )


def _single_currency(validated: ValidatedPlan) -> str | None:
    if validated.plan.filters is None:
        return None
    for condition in validated.plan.filters.conditions:
        column = None
        for table, candidate in validated.referenced_columns:
            if candidate.id == condition.column_id and candidate.is_currency and condition.operator == "eq":
                column = candidate
                break
        if column is not None and condition.value is not None:
            return str(condition.value).upper()
    return None
