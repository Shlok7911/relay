"""Entity keys are unique. Foreign keys and unverified identifiers may repeat."""

from relay.structured.parse import parse_csv_bytes
from relay.structured.profile import profile_sheet
from relay.structured.semantics import assign_role, entity_domain
from relay.structured.validate import collect_reference_keys, validate_sheet


def _prepared(name: str, text: str):
    sheet = parse_csv_bytes(text.encode(), name)
    profile = profile_sheet(sheet, 0)
    assignments = [
        assign_role(column.source_name, column.inferred_type, sheet_name=profile.name)
        for column in profile.columns
    ]
    return profile, assignments


def _codes(profile, assignments, references=None):
    issues = validate_sheet(
        list(profile.columns),
        assignments,
        sheet_name=profile.name,
        references=references,
    )
    return issues


def test_employee_primary_key_duplicates_still_fail():
    profile, assignments = _prepared(
        "employees",
        "employee_id,employee_name,hire_date\nE-1,Amina,2021-03-14\nE-1,Lina,2021-04-01\n",
    )
    assert entity_domain(profile.name, assignments)[0] == "employees"
    errors = [issue for issue in _codes(profile, assignments) if issue.severity == "error"]
    assert any(issue.code == "duplicate_record" and issue.source_value == "E-1" for issue in errors)
    assert profile.columns[0].values == ("E-1", "E-1")


def test_blank_entity_key_is_still_a_blocking_error():
    profile, assignments = _prepared(
        "employees",
        "employee_id,employee_name,hire_date\n,Amina,2021-03-14\nE-2,Lina,2021-04-01\n",
    )
    issues = _codes(profile, assignments)
    missing = [issue for issue in issues if issue.code == "missing_required"]
    assert missing
    assert missing[0].source_value == ""
    assert missing[0].severity == "error"


def test_repeated_foreign_keys_on_an_expense_sheet_are_accepted():
    profile, assignments = _prepared(
        "expenses",
        "expense_id,employee_id,vendor_id,project_id,expense_date,amount,currency\n"
        "X-1,E-1,V-1,P-1,2026-01-12,10,USD\n"
        "X-2,E-1,V-1,P-1,2026-01-13,12,USD\n"
        "X-3,E-1,,P-1,2026-01-14,8,USD\n",
    )
    assert entity_domain(profile.name, assignments)[0] == "expenses"
    issues = _codes(profile, assignments)
    assert [issue for issue in issues if issue.severity == "error"] == []
    vendor = next(column for column in profile.columns if column.source_name == "vendor_id")
    assert vendor.duplicate_count > 0
    assert vendor.values[2] == ""


def test_duplicate_expense_id_still_fails_and_blank_foreign_key_does_not():
    profile, assignments = _prepared(
        "expenses",
        "expense_id,project_id,expense_date,amount,currency\n"
        "X-1,P-1,2026-01-12,10,USD\n"
        "X-1,,2026-01-13,12,USD\n",
    )
    issues = _codes(profile, assignments)
    assert any(issue.code == "duplicate_record" and issue.severity == "error" for issue in issues)
    assert not any(issue.code == "missing_required" and "Project" in issue.message for issue in issues)


def test_unverified_identifier_is_not_treated_as_a_unique_key():
    profile, assignments = _prepared(
        "notes",
        "employee_id,comment\nE-1,first\nE-1,second\n",
    )
    assert entity_domain(profile.name, assignments)[0] is None
    issues = _codes(profile, assignments)
    assert not any(issue.severity == "error" and issue.code == "duplicate_record" for issue in issues)


def test_missing_foreign_key_is_a_warning_when_a_parent_key_exists():
    vendors, vendor_assignments = _prepared(
        "vendors",
        "vendor_id,vendor_name\nV-1,Helix\nV-2,Acme\n",
    )
    expenses, expense_assignments = _prepared(
        "expenses",
        "expense_id,vendor_id,expense_date,amount,currency\n"
        "X-1,V-1,2026-01-12,10,USD\n"
        "X-2,V-9,2026-01-13,12,USD\n"
        "X-3,,2026-01-14,8,USD\n",
    )
    references = collect_reference_keys(
        [
            (vendors.name, list(vendors.columns), vendor_assignments),
            (expenses.name, list(expenses.columns), expense_assignments),
        ]
    )
    assert "vendor_id" in references
    issues = _codes(expenses, expense_assignments, references)
    warnings = [issue for issue in issues if issue.code == "referential_integrity"]
    assert len(warnings) == 1
    assert warnings[0].severity == "warning"
    assert warnings[0].source_value == "V-9"
    assert not any(issue.severity == "error" for issue in issues)


def test_no_referential_warning_without_a_parent_sheet():
    profile, assignments = _prepared(
        "expenses",
        "expense_id,vendor_id,expense_date,amount,currency\nX-1,V-9,2026-01-12,10,USD\n",
    )
    issues = _codes(profile, assignments, collect_reference_keys([(profile.name, list(profile.columns), assignments)]))
    assert not any(issue.code == "referential_integrity" for issue in issues)


def test_identical_rows_stay_warnings():
    profile, assignments = _prepared(
        "vendors",
        "vendor_id,vendor_name\nV-1,Helix\nV-1,Helix\n",
    )
    issues = _codes(profile, assignments)
    assert [issue.code for issue in issues] == ["duplicate_record"]
    assert issues[0].severity == "warning"
