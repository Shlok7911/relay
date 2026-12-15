"""Code-owned canonical entities.

Company-specific column names are not part of this catalog. Generic synonyms such as
``staff_code`` and ``org_unit`` exist so later companies can map their own
headers without a company-specific schema.
"""

from functools import lru_cache

from relay.registry.types import (
    CanonicalEntity,
    CanonicalField,
    Cardinality,
    DanglingPolicy,
    FieldType,
    IdentifierRole,
    Registry,
    RegistryRule,
    Relationship,
    Severity,
)
from relay.registry.validate import ensure_valid

SCHEMA_VERSION = "1.0.0"

# L1 is the most senior organisational level. L10 is the least senior.
JOB_LEVELS: tuple[str, ...] = tuple(f"L{level}" for level in range(1, 11))
EMPLOYMENT_STATUSES: tuple[str, ...] = ("active", "on_leave", "terminated")


def _field(
    name: str,
    data_type: FieldType,
    synonyms: tuple[str, ...],
    *,
    required: bool = False,
    identifier_role: IdentifierRole = IdentifierRole.NONE,
    enum_values: tuple[str, ...] = (),
    ref_target: str | None = None,
    max_length: int | None = None,
) -> CanonicalField:
    return CanonicalField(
        name=name,
        data_type=data_type,
        required=required,
        identifier_role=identifier_role,
        synonyms=synonyms,
        enum_values=enum_values,
        ref_target=ref_target,
        max_length=max_length,
    )


def _identifier(name: str, synonyms: tuple[str, ...]) -> CanonicalField:
    return _field(
        name,
        FieldType.STRING,
        synonyms,
        required=True,
        identifier_role=IdentifierRole.PRIMARY,
        max_length=64,
    )


def _ref(
    name: str,
    target: str,
    synonyms: tuple[str, ...],
    *,
    required: bool,
) -> CanonicalField:
    return _field(
        name,
        FieldType.REF,
        synonyms,
        required=required,
        ref_target=target,
        max_length=64,
    )


def _rel(field: str, target: str, *, dangling: DanglingPolicy) -> Relationship:
    return Relationship(
        field=field,
        target_entity=target,
        cardinality=Cardinality.MANY_TO_ONE,
        dangling=dangling,
    )


def _employee() -> CanonicalEntity:
    return CanonicalEntity(
        key="employee",
        fields=(
            _identifier(
                "employee_id",
                (
                    "employee_id",
                    "employee id",
                    "employee_identifier",
                    "employee identifier",
                    "emp_id",
                    "emp id",
                    "staff_code",
                    "staff code",
                    "personnel_number",
                    "personnel number",
                    "staff_id",
                    "staff id",
                    "employee_number",
                    "employee number",
                ),
            ),
            _field(
                "full_name",
                FieldType.STRING,
                (
                    "full_name",
                    "full name",
                    "employee_full_name",
                    "employee full name",
                    "staff_full_name",
                    "staff full name",
                    "person_name",
                    "person name",
                    "name",
                ),
                max_length=255,
            ),
            _field(
                "email",
                FieldType.STRING,
                (
                    "email",
                    "email_address",
                    "email address",
                    "e-mail",
                    "work_email",
                    "work email",
                ),
                max_length=255,
            ),
            _field(
                "job_level",
                FieldType.ENUM,
                ("job_level", "job level", "grade", "level", "org_level", "org level"),
                enum_values=JOB_LEVELS,
            ),
            _field(
                "job_level_title",
                FieldType.STRING,
                (
                    "job_level_title",
                    "job level title",
                    "level_title",
                    "level title",
                    "grade_title",
                    "grade title",
                ),
                max_length=128,
            ),
            _ref(
                "manager_id",
                "employee",
                (
                    "manager_id",
                    "manager id",
                    "reporting_to",
                    "reporting to",
                    "reports_to",
                    "reports to",
                    "manager",
                    "supervisor_id",
                    "supervisor id",
                ),
                required=False,
            ),
            _field(
                "department",
                FieldType.STRING,
                (
                    "department",
                    "org_unit",
                    "org unit",
                    "organisational_unit",
                    "organisational unit",
                    "organizational_unit",
                    "organizational unit",
                    "dept",
                ),
                max_length=128,
            ),
            _field(
                "job_title",
                FieldType.STRING,
                ("job_title", "job title", "position", "role_title", "role title"),
                max_length=128,
            ),
            _field(
                "location",
                FieldType.STRING,
                (
                    "location",
                    "work_location",
                    "work location",
                    "office_location",
                    "office location",
                    "office",
                    "site",
                    "city",
                ),
                max_length=128,
            ),
            _field(
                "employment_status",
                FieldType.ENUM,
                (
                    "employment_status",
                    "employment status",
                    "employee_status",
                    "employee status",
                    "status",
                ),
                enum_values=EMPLOYMENT_STATUSES,
            ),
            _field(
                "join_date",
                FieldType.DATE,
                (
                    "join_date",
                    "join date",
                    "date_joined",
                    "date joined",
                    "start_date",
                    "start date",
                    "hire_date",
                    "hire date",
                    "date_of_hire",
                    "date of hire",
                ),
            ),
            _field(
                "is_department_leader",
                FieldType.BOOLEAN,
                (
                    "is_department_leader",
                    "department_leader",
                    "department leader",
                    "department_head",
                    "department head",
                    "is_department_head",
                    "is department head",
                    "org_unit_leader",
                    "org unit leader",
                ),
            ),
        ),
        relationships=(
            _rel("manager_id", "employee", dangling=DanglingPolicy.WARNING),
        ),
        rules=(
            RegistryRule(
                code="manager_cycle",
                severity=Severity.ERROR,
                description="A reporting chain that loops, including self-management, is an error.",
            ),
            RegistryRule(
                code="manager_level_inversion",
                severity=Severity.WARNING,
                description=(
                    "L1 is the most senior level and L10 is the least senior. "
                    "A manager with a higher level number than a report is a warning."
                ),
            ),
            RegistryRule(
                code="department_leader_missing_department",
                severity=Severity.ERROR,
                description="A department leader with an empty department is an error.",
            ),
            RegistryRule(
                code="multiple_department_leaders",
                severity=Severity.WARNING,
                description=(
                    "More than one active department leader in the same department is a warning."
                ),
            ),
        ),
    )


def _hr_request() -> CanonicalEntity:
    return CanonicalEntity(
        key="hr_request",
        fields=(
            _identifier(
                "hr_request_id",
                ("hr_request_id", "hr request id", "request_id", "request id"),
            ),
            _ref(
                "employee_id",
                "employee",
                ("employee_id", "employee id", "emp_id", "requester_id", "requester id"),
                required=True,
            ),
            _field(
                "request_type",
                FieldType.STRING,
                ("request_type", "request type", "type"),
                max_length=128,
            ),
            _field(
                "status",
                FieldType.STRING,
                ("status", "request_status", "request status"),
                max_length=64,
            ),
            _field(
                "submitted_on",
                FieldType.DATE,
                ("submitted_on", "submitted on", "submitted_date", "request_date"),
            ),
            _field(
                "description",
                FieldType.STRING,
                ("description", "details"),
                max_length=4000,
            ),
        ),
        relationships=(_rel("employee_id", "employee", dangling=DanglingPolicy.ERROR),),
    )


def _vendor() -> CanonicalEntity:
    return CanonicalEntity(
        key="vendor",
        fields=(
            _identifier("vendor_id", ("vendor_id", "vendor id", "supplier_id", "supplier id")),
            _field(
                "name",
                FieldType.STRING,
                ("name", "vendor_name", "vendor name", "supplier_name", "supplier name"),
                max_length=255,
            ),
            _field(
                "email",
                FieldType.STRING,
                (
                    "email",
                    "email_address",
                    "email address",
                    "poc_email",
                    "contact_email",
                    "primary_contact_email",
                ),
                max_length=255,
            ),
            _field("status", FieldType.STRING, ("status", "vendor_status"), max_length=64),
        ),
    )


def _vendor_ticket() -> CanonicalEntity:
    return CanonicalEntity(
        key="vendor_ticket",
        fields=(
            _identifier(
                "vendor_ticket_id",
                ("vendor_ticket_id", "vendor ticket id", "ticket_id", "ticket id"),
            ),
            _ref(
                "vendor_id",
                "vendor",
                ("vendor_id", "vendor id", "supplier_id", "supplier id"),
                required=True,
            ),
            _ref(
                "assignee_employee_id",
                "employee",
                (
                    "assignee_employee_id",
                    "assignee",
                    "assignee_id",
                    "assignee id",
                    "assigned_to",
                    "assigned to",
                ),
                required=False,
            ),
            _field("subject", FieldType.STRING, ("subject", "title"), max_length=255),
            _field("status", FieldType.STRING, ("status", "ticket_status"), max_length=64),
            _field("opened_on", FieldType.DATE, ("opened_on", "opened on", "opened_date")),
        ),
        relationships=(
            _rel("vendor_id", "vendor", dangling=DanglingPolicy.ERROR),
            _rel("assignee_employee_id", "employee", dangling=DanglingPolicy.WARNING),
        ),
    )


def _expense_claim() -> CanonicalEntity:
    return CanonicalEntity(
        key="expense_claim",
        fields=(
            _identifier(
                "expense_claim_id",
                ("expense_claim_id", "expense claim id", "claim_id", "claim id"),
            ),
            _ref(
                "employee_id",
                "employee",
                ("employee_id", "employee id", "claimant_id", "claimant id"),
                required=True,
            ),
            _field("amount", FieldType.DECIMAL, ("amount", "claim_amount", "total")),
            _field("currency", FieldType.STRING, ("currency", "currency_code"), max_length=8),
            _field(
                "submitted_on",
                FieldType.DATE,
                (
                    "submitted_on",
                    "submitted on",
                    "claim_date",
                    "submitted_date",
                    "submission_date",
                ),
            ),
            _field("status", FieldType.STRING, ("status", "claim_status"), max_length=64),
            _field("description", FieldType.STRING, ("description", "memo"), max_length=4000),
        ),
        relationships=(_rel("employee_id", "employee", dangling=DanglingPolicy.ERROR),),
    )


def _approval() -> CanonicalEntity:
    return CanonicalEntity(
        key="approval",
        fields=(
            _identifier("approval_id", ("approval_id", "approval id")),
            _ref(
                "expense_claim_id",
                "expense_claim",
                ("expense_claim_id", "expense claim id", "claim_id", "claim id"),
                required=True,
            ),
            _ref(
                "approver_employee_id",
                "employee",
                (
                    "approver_employee_id",
                    "approver_id",
                    "approver id",
                    "approver",
                    "approved_by",
                    "approved by",
                ),
                required=True,
            ),
            _field("status", FieldType.STRING, ("status", "decision"), max_length=64),
            _field("decided_on", FieldType.DATE, ("decided_on", "decided on", "decision_date")),
        ),
        relationships=(
            _rel("expense_claim_id", "expense_claim", dangling=DanglingPolicy.ERROR),
            _rel("approver_employee_id", "employee", dangling=DanglingPolicy.ERROR),
        ),
    )


def _client() -> CanonicalEntity:
    return CanonicalEntity(
        key="client",
        fields=(
            _identifier(
                "client_id",
                ("client_id", "client id", "customer_id", "customer id"),
            ),
            _field(
                "name",
                FieldType.STRING,
                ("name", "client_name", "client name", "customer_name", "customer name"),
                max_length=255,
            ),
            _field(
                "email",
                FieldType.STRING,
                ("email", "email_address", "email address"),
                max_length=255,
            ),
            _field("status", FieldType.STRING, ("status", "client_status"), max_length=64),
        ),
    )


def _client_ticket() -> CanonicalEntity:
    return CanonicalEntity(
        key="client_ticket",
        fields=(
            _identifier(
                "client_ticket_id",
                ("client_ticket_id", "client ticket id", "ticket_id", "ticket id"),
            ),
            _ref(
                "client_id",
                "client",
                ("client_id", "client id", "customer_id", "customer id"),
                required=True,
            ),
            _ref(
                "assignee_employee_id",
                "employee",
                (
                    "assignee_employee_id",
                    "assignee",
                    "assignee_id",
                    "assignee id",
                    "assigned_to",
                    "assigned to",
                ),
                required=False,
            ),
            _field("subject", FieldType.STRING, ("subject", "title"), max_length=255),
            _field("status", FieldType.STRING, ("status", "ticket_status"), max_length=64),
            _field("opened_on", FieldType.DATE, ("opened_on", "opened on", "opened_date")),
        ),
        relationships=(
            _rel("client_id", "client", dangling=DanglingPolicy.ERROR),
            _rel("assignee_employee_id", "employee", dangling=DanglingPolicy.WARNING),
        ),
    )


def _meeting() -> CanonicalEntity:
    return CanonicalEntity(
        key="meeting",
        fields=(
            _identifier("meeting_id", ("meeting_id", "meeting id")),
            _ref(
                "client_id",
                "client",
                ("client_id", "client id", "customer_id", "customer id"),
                required=False,
            ),
            _ref(
                "organizer_employee_id",
                "employee",
                (
                    "organizer_employee_id",
                    "organizer_id",
                    "organizer id",
                    "organiser_id",
                    "organizer",
                ),
                required=False,
            ),
            _field("title", FieldType.STRING, ("title", "subject", "meeting_title"), max_length=255),
            _field("starts_at", FieldType.DATETIME, ("starts_at", "start", "start_time")),
            _field("ends_at", FieldType.DATETIME, ("ends_at", "end", "end_time")),
        ),
        relationships=(
            _rel("client_id", "client", dangling=DanglingPolicy.WARNING),
            _rel("organizer_employee_id", "employee", dangling=DanglingPolicy.WARNING),
        ),
    )


def _feedback() -> CanonicalEntity:
    return CanonicalEntity(
        key="feedback",
        fields=(
            _identifier("feedback_id", ("feedback_id", "feedback id")),
            _ref(
                "client_id",
                "client",
                ("client_id", "client id", "customer_id", "customer id"),
                required=True,
            ),
            _field("submitted_on", FieldType.DATE, ("submitted_on", "submitted on", "feedback_date")),
            _field("rating", FieldType.DECIMAL, ("rating", "score")),
            _field("comments", FieldType.STRING, ("comments", "comment", "body"), max_length=4000),
        ),
        relationships=(_rel("client_id", "client", dangling=DanglingPolicy.ERROR),),
    )


def _invoice() -> CanonicalEntity:
    return CanonicalEntity(
        key="invoice",
        fields=(
            _identifier("invoice_id", ("invoice_id", "invoice id", "invoice_number")),
            _ref(
                "client_id",
                "client",
                ("client_id", "client id", "customer_id", "customer id"),
                required=True,
            ),
            _field("amount", FieldType.DECIMAL, ("amount", "invoice_amount", "total")),
            _field("currency", FieldType.STRING, ("currency", "currency_code"), max_length=8),
            _field("issued_on", FieldType.DATE, ("issued_on", "issued on", "invoice_date")),
            _field("due_on", FieldType.DATE, ("due_on", "due on", "due_date")),
            _field("status", FieldType.STRING, ("status", "invoice_status"), max_length=64),
        ),
        relationships=(_rel("client_id", "client", dangling=DanglingPolicy.ERROR),),
    )


def _payment() -> CanonicalEntity:
    return CanonicalEntity(
        key="payment",
        fields=(
            _identifier("payment_id", ("payment_id", "payment id")),
            _ref(
                "invoice_id",
                "invoice",
                ("invoice_id", "invoice id", "invoice_number"),
                required=True,
            ),
            _field("amount", FieldType.DECIMAL, ("amount", "payment_amount", "total")),
            _field("currency", FieldType.STRING, ("currency", "currency_code"), max_length=8),
            _field("paid_on", FieldType.DATE, ("paid_on", "paid on", "payment_date")),
            _field("method", FieldType.STRING, ("method", "payment_method"), max_length=64),
        ),
        relationships=(_rel("invoice_id", "invoice", dangling=DanglingPolicy.ERROR),),
    )


def build_registry() -> Registry:
    registry = Registry(
        version=SCHEMA_VERSION,
        entities=(
            _employee(),
            _hr_request(),
            _vendor(),
            _vendor_ticket(),
            _expense_claim(),
            _approval(),
            _client(),
            _client_ticket(),
            _meeting(),
            _feedback(),
            _invoice(),
            _payment(),
        ),
    )
    ensure_valid(registry)
    return registry


@lru_cache
def get_registry() -> Registry:
    return build_registry()
