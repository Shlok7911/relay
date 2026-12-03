import pytest

from relay.registry.catalog import (
    EMPLOYMENT_STATUSES,
    JOB_LEVELS,
    SCHEMA_VERSION,
    get_registry,
)
from relay.registry.names import normalize_name
from relay.registry.types import (
    CanonicalField,
    FieldType,
    IdentifierRole,
    Registry,
    Severity,
)
from relay.registry.snapshot import registry_document
from relay.registry.validate import ensure_valid

EXPECTED_ENTITIES = {
    "employee",
    "hr_request",
    "vendor",
    "vendor_ticket",
    "expense_claim",
    "approval",
    "client",
    "client_ticket",
    "meeting",
    "feedback",
    "invoice",
    "payment",
}


def test_registry_covers_the_initial_entities():
    registry = get_registry()

    assert registry.version == SCHEMA_VERSION
    assert set(registry.keys()) == EXPECTED_ENTITIES


def test_employee_hierarchy_fields_are_explicit():
    employee = get_registry().entity_for("employee")
    fields = {field.name: field for field in employee.fields}

    assert set(fields) == {
        "employee_id",
        "full_name",
        "email",
        "job_level",
        "job_level_title",
        "manager_id",
        "department",
        "job_title",
        "location",
        "employment_status",
        "join_date",
        "is_department_leader",
    }
    assert "hr_access_tier" not in fields
    assert fields["employee_id"].identifier_role == IdentifierRole.PRIMARY
    assert fields["employee_id"].required is True
    assert fields["job_level"].enum_values == JOB_LEVELS == tuple(f"L{n}" for n in range(1, 11))
    assert fields["job_level"].enum_values[0] == "L1"
    assert fields["job_level"].enum_values[-1] == "L10"
    assert fields["employment_status"].enum_values == EMPLOYMENT_STATUSES
    assert fields["manager_id"].data_type == FieldType.REF
    assert fields["manager_id"].ref_target == "employee"
    assert fields["manager_id"].required is False
    assert fields["full_name"].data_type == FieldType.STRING
    assert fields["full_name"].max_length == 255
    assert "name" in fields["full_name"].synonyms
    assert fields["email"].data_type == FieldType.STRING
    assert fields["email"].max_length == 255
    assert "work_email" in fields["email"].synonyms
    assert fields["location"].data_type == FieldType.STRING
    assert "city" in fields["location"].synonyms
    assert fields["join_date"].data_type == FieldType.DATE
    assert "hire_date" in fields["join_date"].synonyms
    assert fields["is_department_leader"].data_type == FieldType.BOOLEAN
    assert "is_department_head" in fields["is_department_leader"].synonyms
    assert "department_head" in fields["is_department_leader"].synonyms


def test_m1_synonyms_attach_to_existing_fields():
    registry = get_registry()
    vendor_email = registry.entity_for("vendor").field_for("email")
    submitted = registry.entity_for("expense_claim").field_for("submitted_on")
    vendor_ticket = registry.entity_for("vendor_ticket")
    client_ticket = registry.entity_for("client_ticket")

    assert vendor_email.data_type == FieldType.STRING
    assert vendor_email.max_length == 255
    assert {"poc_email", "contact_email", "primary_contact_email"} <= set(vendor_email.synonyms)
    assert submitted.data_type == FieldType.DATE
    assert {"submitted_date", "submission_date"} <= set(submitted.synonyms)
    assert "raised_date" not in {field.name for field in vendor_ticket.fields}
    assert "created_at" not in {field.name for field in client_ticket.fields}
    assert vendor_ticket.field_for("opened_on").data_type == FieldType.DATE
    assert client_ticket.field_for("opened_on").data_type == FieldType.DATE
    assert "category" not in {field.name for field in registry.entity_for("vendor").fields}
    assert "incurred_on" not in {field.name for field in registry.entity_for("expense_claim").fields}


def test_manager_rules_are_separate_from_field_definitions():
    employee = get_registry().entity_for("employee")
    manager = employee.field_for("manager_id")
    relationship = next(item for item in employee.relationships if item.field == "manager_id")
    rules = {rule.code: rule for rule in employee.rules}

    assert manager.synonyms
    assert relationship.target_entity == "employee"
    assert relationship.dangling.value == "warning"
    assert rules["manager_cycle"].severity == Severity.ERROR
    assert rules["manager_level_inversion"].severity == Severity.WARNING
    assert "L1 is the most senior" in rules["manager_level_inversion"].description
    assert "L10 is the least senior" in rules["manager_level_inversion"].description
    assert rules["department_leader_missing_department"].severity == Severity.ERROR
    assert rules["multiple_department_leaders"].severity == Severity.WARNING


def test_header_normalization_collapses_separators():
    assert normalize_name("Staff Code") == normalize_name("staff_code") == "staffcode"
    assert normalize_name("Reporting To") == "reportingto"
    assert normalize_name("Org Unit") == "orgunit"


def test_registry_document_snapshots_the_employee_fields():
    document = registry_document(get_registry())
    employee = next(entity for entity in document["entities"] if entity["key"] == "employee")
    names = {field["name"] for field in employee["fields"]}

    assert document["version"] == SCHEMA_VERSION
    assert {
        "employee_id",
        "full_name",
        "email",
        "job_level",
        "job_level_title",
        "manager_id",
        "department",
        "job_title",
        "location",
        "employment_status",
        "join_date",
        "is_department_leader",
    } <= names


def test_duplicate_synonym_is_rejected():
    employee = get_registry().entity_for("employee")
    extra = CanonicalField(
        name="nickname",
        data_type=FieldType.STRING,
        synonyms=("grade",),
    )
    broken = employee.model_copy(update={"fields": (*employee.fields, extra)})
    registry = Registry(version="test", entities=(broken,))

    with pytest.raises(ValueError, match="grade"):
        ensure_valid(registry)
