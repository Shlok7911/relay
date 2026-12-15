"""Extensible column-meaning registry.

A header is assigned a meaning only when the match is unambiguous and the
confidence clears the threshold. Low-confidence guesses stay as candidates.
"""

import re
from dataclasses import dataclass

CONFIDENCE_THRESHOLD = 0.75
_EXACT_CONFIDENCE = 0.92
_CONFLICT_CONFIDENCE = 0.58
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class SemanticRole:
    name: str
    label: str
    expected_type: str
    required: bool
    identifies: bool
    domains: frozenset[str]
    patterns: frozenset[str]


ROLES: tuple[SemanticRole, ...] = (
    SemanticRole(
        "employee_id",
        "Employee ID",
        "identifier",
        True,
        True,
        frozenset({"employees"}),
        frozenset({"employee_id", "emp_id", "employee_number", "staff_id"}),
    ),
    SemanticRole(
        "employee_name",
        "Employee name",
        "text",
        True,
        False,
        frozenset({"employees"}),
        frozenset({"employee_name", "staff_name", "employee_full_name"}),
    ),
    SemanticRole(
        "department_id",
        "Department ID",
        "identifier",
        True,
        True,
        frozenset({"departments"}),
        frozenset({"department_id", "dept_id"}),
    ),
    SemanticRole(
        "department",
        "Department",
        "text",
        False,
        False,
        frozenset({"departments", "employees"}),
        frozenset({"department", "department_name", "dept", "dept_name"}),
    ),
    SemanticRole(
        "vendor_id",
        "Vendor ID",
        "identifier",
        True,
        True,
        frozenset({"vendors"}),
        frozenset({"vendor_id", "supplier_id"}),
    ),
    SemanticRole(
        "vendor_name",
        "Vendor name",
        "text",
        True,
        False,
        frozenset({"vendors"}),
        frozenset({"vendor_name", "supplier_name", "vendor"}),
    ),
    SemanticRole(
        "contract_id",
        "Contract ID",
        "identifier",
        True,
        True,
        frozenset({"contracts"}),
        frozenset({"contract_id", "contract_number"}),
    ),
    SemanticRole(
        "purchase_order_id",
        "Purchase order",
        "identifier",
        True,
        True,
        frozenset({"purchase_orders"}),
        frozenset({"purchase_order_id", "purchase_order_number", "po_number", "po_id"}),
    ),
    SemanticRole(
        "invoice_number",
        "Invoice number",
        "identifier",
        True,
        True,
        frozenset({"invoices"}),
        frozenset({"invoice_number", "invoice_no", "invoice_id", "invoice_reference"}),
    ),
    SemanticRole(
        "invoice_date",
        "Invoice date",
        "date",
        True,
        False,
        frozenset({"invoices"}),
        frozenset({"invoice_date"}),
    ),
    SemanticRole(
        "due_date",
        "Due date",
        "date",
        False,
        False,
        frozenset({"invoices"}),
        frozenset({"due_date", "payment_due_date"}),
    ),
    SemanticRole(
        "expense_id",
        "Expense ID",
        "identifier",
        True,
        True,
        frozenset({"expenses"}),
        frozenset({"expense_id", "expense_number", "transaction_id"}),
    ),
    SemanticRole(
        "expense_date",
        "Expense date",
        "date",
        False,
        False,
        frozenset({"expenses"}),
        frozenset({"expense_date"}),
    ),
    SemanticRole(
        "reimbursement_id",
        "Reimbursement ID",
        "identifier",
        True,
        True,
        frozenset({"reimbursements"}),
        frozenset({"reimbursement_id", "reimbursement_number"}),
    ),
    SemanticRole(
        "reimbursement_status",
        "Reimbursement status",
        "text",
        False,
        False,
        frozenset({"reimbursements"}),
        frozenset({"reimbursement_status"}),
    ),
    SemanticRole(
        "project_id",
        "Project ID",
        "identifier",
        True,
        True,
        frozenset({"projects"}),
        frozenset({"project_id"}),
    ),
    SemanticRole(
        "project_name",
        "Project name",
        "text",
        False,
        False,
        frozenset({"projects"}),
        frozenset({"project_name", "project"}),
    ),
    SemanticRole(
        "budget_amount",
        "Budget amount",
        "decimal",
        True,
        False,
        frozenset({"budgets"}),
        frozenset({"budget_amount"}),
    ),
    SemanticRole(
        "budget_period",
        "Budget period",
        "text",
        False,
        False,
        frozenset({"budgets"}),
        frozenset({"budget_period", "fiscal_period", "fiscal_year"}),
    ),
    SemanticRole(
        "amount",
        "Amount",
        "decimal",
        True,
        False,
        frozenset({"invoices", "expenses", "budgets", "purchase_orders", "reimbursements"}),
        frozenset({"amount", "total_amount", "invoice_amount", "line_amount", "expense_amount", "po_amount"}),
    ),
    SemanticRole(
        "currency",
        "Currency",
        "currency",
        False,
        False,
        frozenset({"invoices", "expenses", "budgets", "purchase_orders", "reimbursements"}),
        frozenset({"currency", "currency_code", "ccy"}),
    ),
    SemanticRole(
        "email",
        "Email",
        "text",
        False,
        False,
        frozenset({"employees"}),
        frozenset({"email", "email_address", "work_email"}),
    ),
    SemanticRole(
        "hire_date",
        "Hire date",
        "date",
        False,
        False,
        frozenset({"employees"}),
        frozenset({"hire_date", "employee_join_date", "join_date"}),
    ),
    SemanticRole(
        "transaction_date",
        "Transaction date",
        "date",
        False,
        False,
        frozenset({"expenses"}),
        frozenset({"transaction_date"}),
    ),
    SemanticRole(
        "payment_date",
        "Payment date",
        "date",
        False,
        False,
        frozenset({"invoices", "expenses"}),
        frozenset({"payment_date", "paid_date"}),
    ),
    SemanticRole(
        "po_date",
        "Purchase order date",
        "date",
        False,
        False,
        frozenset({"purchase_orders"}),
        frozenset({"po_date", "purchase_order_date"}),
    ),
    SemanticRole(
        "project_start_date",
        "Project start date",
        "date",
        False,
        False,
        frozenset({"projects"}),
        frozenset({"project_start_date", "project_start"}),
    ),
    SemanticRole(
        "project_end_date",
        "Project end date",
        "date",
        False,
        False,
        frozenset({"projects"}),
        frozenset({"project_end_date", "project_end"}),
    ),
    SemanticRole(
        "created_at",
        "Created at",
        "date",
        False,
        False,
        frozenset(),
        frozenset({"created_at", "created_on"}),
    ),
    SemanticRole(
        "updated_at",
        "Updated at",
        "date",
        False,
        False,
        frozenset(),
        frozenset({"updated_at", "updated_on"}),
    ),
)


def _pattern_index() -> dict[str, SemanticRole]:
    found: dict[str, SemanticRole] = {}
    for role in ROLES:
        for pattern in role.patterns:
            previous = found.get(pattern)
            if previous is not None:
                raise RuntimeError(f"Semantic pattern {pattern} belongs to {previous.name} and {role.name}.")
            found[pattern] = role
    return found


PATTERN_INDEX = _pattern_index()
ROLE_BY_NAME = {role.name: role for role in ROLES}

# Date columns are not interchangeable. The kind is what a metric may use.
DATE_KINDS: dict[str, str] = {
    "expense_date": "expenditure",
    "transaction_date": "expenditure",
    "invoice_date": "invoice",
    "due_date": "due",
    "payment_date": "payment",
    "po_date": "purchase",
    "hire_date": "employment",
    "project_start_date": "project_lifecycle",
    "project_end_date": "project_lifecycle",
    "created_at": "system",
    "updated_at": "system",
}

_EXACT_DOMAINS = frozenset(
    {
        "employees",
        "departments",
        "vendors",
        "contracts",
        "purchase_orders",
        "invoices",
        "expenses",
        "reimbursements",
        "projects",
        "budgets",
    }
)
_TOKEN_DOMAINS = {
    "employee": "employees",
    "employees": "employees",
    "vendor": "vendors",
    "vendors": "vendors",
    "invoice": "invoices",
    "invoices": "invoices",
    "expense": "expenses",
    "expenses": "expenses",
    "project": "projects",
    "projects": "projects",
    "department": "departments",
    "departments": "departments",
    "budget": "budgets",
    "budgets": "budgets",
    "contract": "contracts",
    "contracts": "contracts",
    "reimbursement": "reimbursements",
    "reimbursements": "reimbursements",
}
# A bare start_date is not a hire date and not a project start until the sheet says which.
_CONTEXT_DATES: dict[str, tuple[tuple[str, str], ...]] = {
    "start_date": (
        ("projects", "project_start_date"),
        ("employees", "hire_date"),
    ),
}


@dataclass(frozen=True)
class RoleCandidate:
    role: str
    confidence: float


@dataclass(frozen=True)
class SemanticAssignment:
    role: str | None
    confidence: float | None
    origin: str
    validation_status: str
    candidates: tuple[RoleCandidate, ...]


def normalize_header(name: str) -> str:
    return _NON_ALNUM.sub("_", name.strip().lower()).strip("_")


def role_label(name: str | None) -> str | None:
    if name is None:
        return None
    role = ROLE_BY_NAME.get(name)
    return role.label if role is not None else name


def domain_label(name: str | None) -> str | None:
    if name is None:
        return None
    return name.replace("_", " ").capitalize()


def sheet_domain_hint(sheet_name: str | None) -> str | None:
    """Map a sheet or file name to an entity domain when the name is unambiguous."""

    key = normalize_header(sheet_name or "")
    if not key:
        return None
    if key in _EXACT_DOMAINS:
        return key
    tokens = [part for part in key.split("_") if part]
    found: set[str] = set()
    if "purchase" in tokens and ("order" in tokens or "orders" in tokens):
        found.add("purchase_orders")
    for token in tokens:
        if token in {"purchase", "order", "orders"}:
            continue
        domain = _TOKEN_DOMAINS.get(token)
        if domain is not None:
            found.add(domain)
    if len(found) == 1:
        return next(iter(found))
    return None


def entity_domain(
    sheet_name: str | None,
    assignments: list[SemanticAssignment],
) -> tuple[str | None, float | None]:
    """Sheet entity from column roles, with the sheet name used only as a tie-break.

    A confident column vote wins. When that vote is absent, the sheet name can
    supply the entity only if at least one assigned role belongs to that domain.
    """

    inferred, confidence = suggest_domain(assignments)
    if inferred is not None:
        return inferred, confidence
    hinted = sheet_domain_hint(sheet_name)
    if hinted is None:
        return None, None
    assigned = [item for item in assignments if item.role is not None]
    if not assigned:
        return None, None
    support = 0
    for item in assigned:
        role = ROLE_BY_NAME.get(item.role or "")
        if role is not None and hinted in role.domains:
            support += 1
    if support < 1:
        return None, None
    return hinted, round(support / len(assigned), 3)


def assign_role(
    source_name: str,
    inferred_type: str,
    *,
    sheet_name: str | None = None,
) -> SemanticAssignment:
    key = normalize_header(source_name)
    contextual = _CONTEXT_DATES.get(key)
    if contextual is not None:
        hinted = sheet_domain_hint(sheet_name)
        if hinted is not None:
            for domain, role_name in contextual:
                if hinted == domain:
                    return _assignment_for(ROLE_BY_NAME[role_name], inferred_type)
        candidates = tuple(RoleCandidate(role_name, _CONFLICT_CONFIDENCE) for _domain, role_name in contextual)
        return SemanticAssignment(None, _CONFLICT_CONFIDENCE, "unresolved", "unresolved", candidates)
    role = PATTERN_INDEX.get(key)
    if role is None:
        return SemanticAssignment(None, None, "unresolved", "unresolved", ())
    return _assignment_for(role, inferred_type)


def _assignment_for(role: SemanticRole, inferred_type: str) -> SemanticAssignment:
    confidence = _EXACT_CONFIDENCE if _type_compatible(inferred_type, role.expected_type) else _CONFLICT_CONFIDENCE
    candidate = RoleCandidate(role.name, confidence)
    if confidence < CONFIDENCE_THRESHOLD:
        return SemanticAssignment(None, confidence, "unresolved", "unresolved", (candidate,))
    return SemanticAssignment(role.name, confidence, "system", "inferred", ())


def suggest_domain(assignments: list[SemanticAssignment]) -> tuple[str | None, float | None]:
    assigned = [item for item in assignments if item.role is not None]
    if len(assigned) < 2:
        return None, None
    scores: dict[str, int] = {}
    for item in assigned:
        role = ROLE_BY_NAME.get(item.role or "")
        if role is None:
            continue
        for domain in role.domains:
            scores[domain] = scores.get(domain, 0) + 1
    if not scores:
        return None, None
    best_count = max(scores.values())
    leaders = [domain for domain, count in scores.items() if count == best_count]
    if len(leaders) != 1 or best_count < 2:
        return None, None
    confidence = round(best_count / len(assigned), 3)
    if confidence < 0.5:
        return None, None
    return leaders[0], confidence


def _type_compatible(inferred_type: str, expected_type: str) -> bool:
    if inferred_type in {"unknown", "string"}:
        return True
    if expected_type == "identifier":
        return inferred_type in {"string", "integer"}
    if expected_type == "text":
        return inferred_type == "string"
    if expected_type == "date":
        return inferred_type in {"date", "datetime"}
    if expected_type == "decimal":
        return inferred_type in {"decimal", "integer"}
    if expected_type == "currency":
        return inferred_type == "string"
    return True
