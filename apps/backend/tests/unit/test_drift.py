"""Structural drift classification. No database and no relationship resolution."""

from relay.ingestion.drift import compare_structure, structure_document


def _structure(sheets, candidates=()):
    return structure_document(sheets, candidates)


def test_missing_snapshot_has_no_drift():
    current = _structure([("staff", "employee", [("employee_id", "string")])])

    assert compare_structure(None, current) == ()


def test_normalized_header_is_not_drift():
    previous = _structure([("Staff", "employee", [("Staff Code", "string")])])
    current = _structure([("staff", "employee", [("staff_code", "string")])])

    assert compare_structure(previous, current) == ()


def test_one_header_change_is_a_rename():
    previous = _structure([("staff", "employee", [("employee_id", "string"), ("department", "string")])])
    current = _structure([("staff", "employee", [("employee_id", "string"), ("division", "string")])])

    drift = compare_structure(previous, current)

    assert [item.kind for item in drift] == ["column_renamed"]
    assert drift[0].source_field == "department"
    assert drift[0].other_field == "division"


def test_several_header_changes_stay_added_and_removed():
    previous = _structure([("staff", "employee", [("employee_id", "string"), ("department", "string")])])
    current = _structure([("staff", "employee", [("badge", "string"), ("city", "string")])])

    kinds = {item.kind for item in compare_structure(previous, current)}

    assert kinds == {"column_added", "column_removed"}
    assert "column_renamed" not in kinds


def test_type_classification_and_candidate_changes_are_separate():
    previous = _structure(
        [("staff", "employee", [("employee_id", "string"), ("department", "string")])],
        [("staff", "manager_id", "staff", "employee_id", "identifier_reference")],
    )
    current = _structure(
        [("staff", "vendor", [("employee_id", "string"), ("department", "date")])],
        [("staff", "city", "staff", "employee_id", "identifier_reference")],
    )

    drift = {item.kind: item for item in compare_structure(previous, current)}

    assert drift["type_changed"].source_field == "department"
    assert drift["type_changed"].previous_value == "string"
    assert drift["type_changed"].current_value == "date"
    assert drift["classification_changed"].previous_value == "employee"
    assert drift["classification_changed"].current_value == "vendor"
    assert drift["relationship_removed"].source_field == "manager_id"
    assert drift["relationship_added"].source_field == "city"


def test_sheet_presence_is_reported_without_expanding_its_columns():
    previous = _structure([("staff", "employee", [("employee_id", "string")])])
    current = _structure(
        [
            ("staff", "employee", [("employee_id", "string")]),
            ("vendors", "vendor", [("vendor_id", "string")]),
        ]
    )

    drift = compare_structure(previous, current)

    assert [(item.kind, item.sheet_name) for item in drift] == [("sheet_added", "vendors")]


def test_a_type_change_prevents_a_rename_guess():
    previous = _structure([("staff", "employee", [("employee_id", "string"), ("department", "string")])])
    current = _structure([("staff", "employee", [("employee_id", "date"), ("division", "string")])])

    kinds = {item.kind for item in compare_structure(previous, current)}

    assert "column_renamed" not in kinds
    assert {"column_added", "column_removed", "type_changed"} <= kinds
