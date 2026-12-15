"""Follow-up deltas and the business context carried between turns.

Dataset names and metric ids are hints. Callers re-resolve them against the
current workspace catalog before any query runs.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from relay.structured.validate import CURRENCY_CODES

TimeGrain = Literal["day", "month", "quarter", "year"]
AggregationMode = Literal["sum", "count", "rows", "max"]

_ALLOWED_METRICS = frozenset(
    {
        "transaction_expenditure",
        "operating_expenses",
        "project_expenditure",
        "department_budget",
        "invoice_total",
        "payment",
        "employee_count",
        "project_count",
        "purchase_order_total",
    }
)
_ALLOWED_FILTERS = frozenset({"department", "vendor", "currency", "amount", "status"})
_ALLOWED_GROUPS = frozenset({"department", "vendor", "project", "period"})
_NOT_DEPARTMENT = frozenset(
    {
        "that",
        "those",
        "this",
        "them",
        "the",
        "only",
        "for",
        "paid",
        "approved",
        "allocation",
        "invoice",
        "invoices",
        "show",
        "quarter",
        "month",
        "year",
    }
)

_GRAIN = (
    ("day", re.compile(r"\b(?:by|per|each)\s+days?\b|\bdaily\b", re.IGNORECASE)),
    ("month", re.compile(r"\b(?:by|per|each)\s+months?\b|\bmonthly\b", re.IGNORECASE)),
    ("quarter", re.compile(r"\b(?:by|per|each|into)\s+quarters?\b|\bquarterly\b", re.IGNORECASE)),
    ("year", re.compile(r"\b(?:by|per|each)\s+years?\b|\byearly\b|\bannually\b", re.IGNORECASE)),
)
_LAST_YEAR = re.compile(r"\blast\s+year\b", re.IGNORECASE)
_LAST_QUARTER = re.compile(r"\blast\s+quarter\b", re.IGNORECASE)
_YEAR = re.compile(r"\b(?:fy\s*|fiscal\s+year\s+)?((?:19|20)\d{2})\b", re.IGNORECASE)
_ONLY = re.compile(r"\bonly\s+([A-Za-z][A-Za-z&]+(?:\s+[A-Za-z][A-Za-z&]+)?)", re.IGNORECASE)
_PAID = re.compile(r"\bpaid\s+invoices?\b|\bonly\s+paid\b", re.IGNORECASE)
_COMPARE_WITH = re.compile(r"\bcompare\s+(?:it|that|them)\s+with\s+([A-Za-z][A-Za-z&]+)", re.IGNORECASE)
_HIGHEST = re.compile(r"\b(?:highest|maximum|most|largest|top)\b", re.IGNORECASE)
_TOP_N = re.compile(r"\btop\s+(\d+|three|five|ten)\b", re.IGNORECASE)
_TOP_WORDS = {"three": 3, "five": 5, "ten": 10}
_LOWEST = re.compile(r"\b(?:lowest|minimum|least|smallest)\b", re.IGNORECASE)
_INSTEAD = re.compile(r"\binstead\b", re.IGNORECASE)
_VENDOR = re.compile(r"\b(?:by|per)\s+vendors?\b", re.IGNORECASE)
_DEPARTMENT = re.compile(r"\b(?:by|per|which)\s+departments?\b", re.IGNORECASE)
_SAME = re.compile(r"\b(?:do the same|same for|break (?:that|it) down)\b", re.IGNORECASE)
_ACTUALS = re.compile(r"\b(?:against|with)\s+actuals?\b", re.IGNORECASE)
_AMBIGUOUS = re.compile(r"^(?:compare|show)\s+expenses\.?$", re.IGNORECASE)
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_PROJECT_GROUP = re.compile(
    r"\b(?:by|per)\s+projects?\b|\bgrouped by project(?:_id)?\b",
    re.IGNORECASE,
)
_THOSE_PROJECTS = re.compile(
    r"\b(?:what|how) about (?:those|these|the) projects\b|\bthose projects\b",
    re.IGNORECASE,
)
_SHOW_PROJECT_EXPENDITURE = re.compile(r"\bshow project expenditure\b", re.IGNORECASE)
_SOURCE_CURRENCY = re.compile(
    r"^(?:(?:and |also |now )?(?:what|how) about |same for |and |also )?([A-Za-z]{3})\??$",
    re.IGNORECASE,
)


class MemoryFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    operator: str
    value: str


class StructuredMemory(BaseModel):
    """Server-built snapshot of the last structured answer. Revalidated every turn."""

    model_config = ConfigDict(extra="forbid")

    metric_id: str
    secondary_metric_id: str | None = None
    budget_stem: str | None = None
    grain: TimeGrain | None = None
    period_start: date | None = None
    period_end: date | None = None
    period_label: str | None = None
    group_by: list[str] = Field(default_factory=list)
    filters: list[MemoryFilter] = Field(default_factory=list)
    comparison: bool = False
    aggregation: AggregationMode = "sum"
    dataset_name: str | None = None
    reporting_currency: str | None = None
    conversion_mode: str | None = None
    valuation_purpose: str | None = None
    relationship_ids: list[str] = Field(default_factory=list)
    source_table_id: str | None = None
    source_grain: str | None = None
    join_summary: str | None = None
    result_limit: int | None = None


@dataclass
class FollowUpDelta:
    recognized: bool = False
    grain: TimeGrain | None = None
    replace_group: tuple[str, ...] | None = None
    add_group: tuple[str, ...] = ()
    period_start: date | None = None
    period_end: date | None = None
    period_label: str | None = None
    replace_period: bool = False
    filters: list[tuple[str, str, str]] = field(default_factory=list)
    extreme: Literal["max", "min"] | None = None
    budget_stem: str | None = None
    compare_department: str | None = None
    new_metric: str | None = None
    secondary_metric: str | None = None
    reporting_currency: str | None = None
    conversion_mode: str | None = None
    result_limit: int | None = None
    ambiguous: str | None = None
    options: tuple[str, ...] = ()
    explain: bool = False
    project_reference: bool = False


def clean_memory(memory: StructuredMemory | None) -> StructuredMemory | None:
    """Drop client fields that are not a known metric, filter, or grouping."""

    if memory is None:
        return None
    if memory.metric_id not in _ALLOWED_METRICS:
        return None
    secondary = memory.secondary_metric_id
    if secondary is not None and secondary not in _ALLOWED_METRICS:
        secondary = None
    filters = [
        item
        for item in memory.filters
        if item.kind in _ALLOWED_FILTERS and item.operator in {"eq", "neq", "gt", "gte", "lt", "lte", "in"} and item.value
    ]
    groups = [item for item in memory.group_by if item in _ALLOWED_GROUPS]
    dataset = (memory.dataset_name or "").strip() or None
    relationships = [item for item in memory.relationship_ids if _UUID.fullmatch(item)]
    source_table = memory.source_table_id if memory.source_table_id and _UUID.fullmatch(memory.source_table_id) else None
    limit = memory.result_limit if memory.result_limit is not None and 1 <= memory.result_limit <= 200 else None
    return memory.model_copy(
        update={
            "secondary_metric_id": secondary,
            "filters": filters,
            "group_by": groups,
            "dataset_name": dataset,
            "relationship_ids": relationships,
            "source_table_id": source_table,
            "source_grain": (memory.source_grain or "").strip() or None,
            "join_summary": (memory.join_summary or "").strip() or None,
            "result_limit": limit,
            "comparison": bool(memory.comparison and secondary),
            "valuation_purpose": memory.valuation_purpose
            if memory.valuation_purpose
            in {"informational", "management_reporting", "financial_reporting", "accounting", "settlement"}
            else None,
        }
    )


def parse_follow_up(question: str, *, today: date) -> FollowUpDelta:
    """Read only the dimensions a follow-up explicitly changes."""

    text = question.strip()
    delta = FollowUpDelta()
    if not text:
        return delta
    if _AMBIGUOUS.fullmatch(text):
        delta.recognized = True
        delta.ambiguous = "Which expenses should I use?"
        delta.options = ("Transaction expenditure", "Reported operating expenses", "Project expenditure")
        return delta
    lowered = text.lower()
    if re.match(r"^(?:and |also |so )?why\b", lowered) and len(text.split()) <= 10:
        delta.recognized = True
        delta.explain = True
        if re.fullmatch(r"(?:and |also |so )?why\??", lowered):
            return delta
    if re.search(r"\b(?:add|combine)\b", lowered) and re.search(r"\b(?:usd|qar|currencies|currency)\b", lowered):
        delta.recognized = True
        delta.ambiguous = (
            "I won't add amounts across currencies. Ask for one currency, or ask to see them separately."
        )
        return delta
    if "quarterly allocation" in lowered or "quarterly budget" in lowered:
        if "annual" in lowered:
            delta.recognized = True
            delta.ambiguous = "Should I use quarterly allocation or annual approved budget?"
            delta.options = ("Quarterly allocation", "Annual approved budget")
            return delta
        delta.budget_stem = "quarterly_allocation"
        delta.recognized = True
    elif "annual approved" in lowered or "annual budget" in lowered:
        delta.budget_stem = "annual_approved_budget"
        delta.recognized = True
    for grain, pattern in _GRAIN:
        if pattern.search(text):
            delta.grain = grain  # type: ignore[assignment]
            delta.recognized = True
            break
    if _HIGHEST.search(text) and "quarter" in lowered and delta.grain is None:
        delta.grain = "quarter"
        delta.recognized = True
    if _LAST_YEAR.search(text):
        year = today.year - 1
        delta.period_start = date(year, 1, 1)
        delta.period_end = date(year, 12, 31)
        delta.period_label = str(year)
        delta.replace_period = True
        delta.recognized = True
    elif _LAST_QUARTER.search(text):
        start, end, label = _previous_quarter(today)
        delta.period_start = start
        delta.period_end = end
        delta.period_label = label
        delta.replace_period = True
        delta.recognized = True
    else:
        years = [int(match.group(1)) for match in _YEAR.finditer(text)]
        unique = list(dict.fromkeys(years))
        if len(unique) > 1:
            delta.recognized = True
            delta.ambiguous = "Which year should I use, " + " or ".join(str(year) for year in unique) + "?"
            delta.options = tuple(str(year) for year in unique)
            return delta
        if len(unique) == 1:
            year = unique[0]
            delta.period_start = date(year, 1, 1)
            delta.period_end = date(year, 12, 31)
            delta.period_label = str(year)
            delta.replace_period = True
            delta.recognized = True
    if _PAID.search(text):
        delta.filters.append(("status", "eq", "Paid"))
        delta.recognized = True
    else:
        only = _ONLY.search(text)
        if only:
            department = _department(only.group(1))
            if department:
                delta.filters.append(("department", "eq", department))
                delta.recognized = True
    compared = _COMPARE_WITH.search(text)
    if compared:
        department = _department(compared.group(1))
        if department:
            delta.compare_department = department
            delta.recognized = True
    if _ACTUALS.search(text):
        delta.secondary_metric = "transaction_expenditure"
        delta.recognized = True
    if re.search(r"\binvoices?\b", text, re.IGNORECASE) and re.search(
        r"\b(?:instead|switch to|now show)\b", text, re.IGNORECASE
    ):
        delta.new_metric = "invoice_total"
        delta.recognized = True
    groups: list[str] = []
    if _VENDOR.search(text):
        groups.append("vendor")
    if _DEPARTMENT.search(text):
        groups.append("department")
    if _PROJECT_GROUP.search(text):
        groups.append("project")
    if _SHOW_PROJECT_EXPENDITURE.search(text):
        delta.new_metric = "project_expenditure"
        delta.replace_group = ()
        delta.recognized = True
    if _THOSE_PROJECTS.search(text) and "project" not in groups:
        delta.project_reference = True
        delta.recognized = True
    currency_switch = _SOURCE_CURRENCY.fullmatch(text.strip())
    if currency_switch and currency_switch.group(1).upper() in CURRENCY_CODES:
        delta.filters.append(("currency", "eq", currency_switch.group(1).upper()))
        delta.recognized = True
    if groups:
        delta.recognized = True
        if _INSTEAD.search(text):
            delta.replace_group = tuple(groups)
        else:
            delta.add_group = tuple(groups)
    top = _TOP_N.search(text)
    if top:
        token = top.group(1).lower()
        delta.result_limit = _TOP_WORDS[token] if token in _TOP_WORDS else int(token)
        delta.recognized = True
    elif _HIGHEST.search(text):
        delta.extreme = "max"
        delta.recognized = True
    elif _LOWEST.search(text):
        delta.extreme = "min"
        delta.recognized = True
    if _SAME.search(text):
        delta.recognized = True
    convert = re.search(
        r"\b(?:convert(?:ed)?|conversion)\s+(?:.{0,24}?)(?:to|into)\s+([A-Za-z]{3})\b|\b(?:in|into|to)\s+([A-Za-z]{3})\b",
        text,
        re.IGNORECASE,
    )
    if convert:
        code = (convert.group(1) or convert.group(2) or "").upper()
        if len(code) == 3:
            delta.reporting_currency = code
            delta.recognized = True
    if (
        re.search(r"\bcompare (?:that|it|them) with\b", text, re.IGNORECASE)
        and not delta.replace_period
        and delta.compare_department is None
    ):
        delta.recognized = True
        delta.ambiguous = "What should I compare that with?"
        delta.options = ("Another year", "Another department")
        return delta
    if re.fullmatch(
        r"(?:and |also )?(?:that|those|the same period|the department|that department)\.?",
        lowered,
    ):
        delta.recognized = True
    return delta


def _department(value: str) -> str | None:
    parts = value.split()
    while parts and parts[0].lower() in _NOT_DEPARTMENT:
        parts = parts[1:]
    if not parts or parts[0].lower() in _NOT_DEPARTMENT:
        return None
    return " ".join(parts)


def _previous_quarter(today: date) -> tuple[date, date, str]:
    current = (today.month - 1) // 3 + 1
    if current == 1:
        year, quarter = today.year - 1, 4
    else:
        year, quarter = today.year, current - 1
    start_month = (quarter - 1) * 3 + 1
    end_month = start_month + 2
    last_day = calendar.monthrange(year, end_month)[1]
    return date(year, start_month, 1), date(year, end_month, last_day), f"Q{quarter} {year}"
