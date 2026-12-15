"""Reject date columns that do not match the metric the question asked for.

Lifecycle, system, invoice, and payment dates are not substitutes for a
transaction date. This check runs after plan validation and before SQL.
"""

import re
from dataclasses import dataclass

from relay.structured.query.validate import PlanValidationError, ValidatedPlan
from relay.structured.semantics import DATE_KINDS

_EXPENDITURE = re.compile(r"\b(expenditure|expenditures|spent|spending|expenses|expense)\b", re.IGNORECASE)
_PAYMENT = re.compile(r"\bpayments?\b|\bpayment date\b", re.IGNORECASE)
_INVOICE = re.compile(r"\binvoices?\b", re.IGNORECASE)
_PROJECT_COUNT = re.compile(
    r"\b(project counts?|number of projects|how many projects|count of projects)\b",
    re.IGNORECASE,
)
_EMPLOYEE_COUNT = re.compile(
    r"\b(employee counts?|number of employees|how many employees|headcount)\b",
    re.IGNORECASE,
)
_PROJECT_START = re.compile(r"\b(start date|project start|started|starting)\b", re.IGNORECASE)
_PROJECT_END = re.compile(r"\b(end date|project end|completion|completed)\b", re.IGNORECASE)
_EMPLOYMENT = re.compile(r"\b(join|joined|joining|hire date|hired)\b", re.IGNORECASE)
_TIME_SCOPE = re.compile(
    r"\b("
    r"q[1-4]|quarter|quarters|daily|per day|monthly|month|year|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"grouped by|group by|by date|"
    r"\d{4}"
    r")\b",
    re.IGNORECASE,
)

_OPERATING_EXPENSE = re.compile(
    r"\boperating\s+(?:expenses|expense|expenditure|expenditures|costs)\b|\breported\s+operating\b",
    re.IGNORECASE,
)
_PROJECT_EXPENDITURE = re.compile(
    r"\bproject\s+(?:expenditure|expenditures|spend(?:ing)?|spent|expenses|expense)\b"
    r"|\b(?:expenditure|expenditures|spend(?:ing)?|spent)\s+on\s+projects?\b",
    re.IGNORECASE,
)

_EXPENDITURE_ROLES = frozenset({"expense_date", "transaction_date"})
_INVOICE_ROLES = frozenset({"invoice_date"})
_PAYMENT_ROLES = frozenset({"payment_date"})
_PROJECT_START_ROLES = frozenset({"project_start_date"})
_PROJECT_END_ROLES = frozenset({"project_end_date"})
_EMPLOYMENT_ROLES = frozenset({"hire_date"})

_NO_EXPENDITURE_DATE = (
    "No transaction date is available for expenditure. "
    "A project start date, invoice date, payment date, employee joining date, "
    "or upload timestamp cannot be substituted."
)
_PROJECT_EXPENDITURE_DATE = (
    "Project expenditure totals do not have a compatible expenditure date. "
    "A project start date cannot be used to manufacture a time breakdown."
)
_OPERATING_DATE = (
    "Reported operating expenses use their reporting period. "
    "A transaction date, invoice date, or project start date is not a substitute."
)


@dataclass(frozen=True)
class DatePolicy:
    metric: str
    allowed_roles: frozenset[str]
    requires_date: bool
    explanation: str


def date_policy(question: str) -> DatePolicy | None:
    """Return the date roles a timed question may use, or None when unconstrained."""

    text = question.strip()
    if not text or _TIME_SCOPE.search(text) is None:
        return None
    # Operating expenses and project expenditure are not transaction expenditure.
    # Check them before the generic expenditure wording they share.
    if _OPERATING_EXPENSE.search(text):
        return DatePolicy("operating expenses", frozenset(), False, _OPERATING_DATE)
    if _PROJECT_EXPENDITURE.search(text):
        return DatePolicy("project expenditure", _EXPENDITURE_ROLES, True, _PROJECT_EXPENDITURE_DATE)
    if _EXPENDITURE.search(text):
        return DatePolicy("expenditure", _EXPENDITURE_ROLES, True, _NO_EXPENDITURE_DATE)
    if _PAYMENT.search(text):
        return DatePolicy(
            "payment",
            _PAYMENT_ROLES,
            True,
            "No payment date is available. An invoice date is not a payment date.",
        )
    if _INVOICE.search(text):
        return DatePolicy(
            "invoice total",
            _INVOICE_ROLES,
            True,
            "No invoice date is available. A due date or payment date was not used in its place.",
        )
    if _PROJECT_COUNT.search(text):
        allowed = frozenset()
        if _PROJECT_START.search(text):
            allowed |= _PROJECT_START_ROLES
        if _PROJECT_END.search(text):
            allowed |= _PROJECT_END_ROLES
        if not allowed:
            allowed = _PROJECT_START_ROLES | _PROJECT_END_ROLES
        return DatePolicy(
            "project count",
            allowed,
            True,
            "Project counts need a project start or end date, not a transaction or hire date.",
        )
    if _EMPLOYEE_COUNT.search(text) and _EMPLOYMENT.search(text):
        return DatePolicy(
            "employee count",
            _EMPLOYMENT_ROLES,
            True,
            "Employee counts by joining date need a hire or joining date, not a transaction date.",
        )
    return None


def check_temporal_compatibility(question: str, validated: ValidatedPlan) -> None:
    """Raise when the plan's date columns do not match the question's metric."""

    policy = date_policy(question)
    if policy is None:
        return
    used = list(validated.temporal_columns_used)
    allowed_used = [column for _table, column in used if column.semantic_role in policy.allowed_roles]
    for table, column in used:
        if column.semantic_role in policy.allowed_roles:
            continue
        kind = DATE_KINDS.get(column.semantic_role or "")
        if kind is None:
            described = f"'{table.name}.{column.source_name}' has no {policy.metric} date role"
        else:
            described = f"'{table.name}.{column.source_name}' is a {kind.replace('_', ' ')} date"
        raise PlanValidationError(
            "incompatible_date_role",
            f"{described} and cannot be used for {policy.metric}. {policy.explanation}",
        )
    if policy.requires_date and not allowed_used:
        raise PlanValidationError("missing_transaction_date", policy.explanation)
