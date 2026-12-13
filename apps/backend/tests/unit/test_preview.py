"""Import preview assembly without a database."""

import ast
from pathlib import Path

from relay.ingestion.preview import MappedColumn, build_preview
from relay.registry.catalog import get_registry
from relay.schemas.relationships import ResolvedIssue, ResolvedLink, SourceSheet

MODULE = Path(__file__).resolve().parents[2] / "src" / "relay" / "ingestion" / "preview.py"


def test_preview_module_does_not_import_a_database_or_the_api():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    lowered = [name.lower() for name in imported]
    assert not any(name.startswith("relay.ingestion.relationships") for name in lowered)
    assert not any("sqlalchemy" in name or "fastapi" in name for name in lowered)


def _sheet(name: str, entity: str | None, headers: list[str], rows: list[list[str]]) -> SourceSheet:
    return SourceSheet(
        name=name,
        classified_entity=entity,
        headers=tuple(headers),
        rows=tuple(tuple(row) for row in rows),
        source_rows=tuple(range(1, len(rows) + 1)),
    )


def _map(sheet: str, source: str, entity: str, field: str, spec: str | None = None) -> MappedColumn:
    return MappedColumn(sheet, source, entity, field, "map", spec)


def _link(
    sheet: str,
    row: int,
    field: str,
    status: str,
    *,
    target_sheet: str | None = None,
    target_row: int | None = None,
    target_id: str | None = None,
    target_entity: str = "employee",
    raw: str = "",
) -> ResolvedLink:
    return ResolvedLink(
        sheet_name=sheet,
        source_row=row,
        source_field=field,
        source_entity=None,
        source_identifier=None,
        canonical_field=field,
        target_entity=target_entity,
        reference_value=raw,
        normalized_value=raw or None,
        status=status,
        target_sheet=target_sheet,
        target_source_row=target_row,
        target_source_identifier=target_id,
    )


def test_custom_values_are_kept_and_ignored_values_are_absent():
    plan = build_preview(
        (
            _sheet(
                "Employees",
                "employee",
                ["employee_id", "employment_status", "hr_access_tier", "notes"],
                [["EMP-0001", " Active ", " Restricted ", "secret"]],
            ),
        ),
        (
            _map("Employees", "employee_id", "employee", "employee_id"),
            _map("Employees", "employment_status", "employee", "employment_status", "enum"),
            MappedColumn("Employees", "hr_access_tier", "employee", None, "custom"),
            MappedColumn("Employees", "notes", "employee", None, "ignore"),
        ),
        (),
        (),
        get_registry(),
    )
    row = plan.rows[0]
    values = {field.name: field.value for field in row.fields}

    assert row.row_outcome == "valid"
    assert row.proposed_action == "insert"
    assert values["employment_status"] == "active"
    assert values["hr_access_tier"] == "Restricted"
    assert "notes" not in values
    assert plan.ready_to_commit
    assert plan.records_to_insert == (row,)


def test_manager_reference_uses_the_resolved_business_key():
    plan = build_preview(
        (
            _sheet(
                "Employees",
                "employee",
                ["employee_id", "manager_id"],
                [["EMP-0001", ""], ["EMP-0002", "EMP-0001"]],
            ),
        ),
        (
            _map("Employees", "employee_id", "employee", "employee_id"),
            _map("Employees", "manager_id", "employee", "manager_id"),
        ),
        (
            _link("Employees", 1, "manager_id", "empty"),
            _link(
                "Employees",
                2,
                "manager_id",
                "resolved",
                target_sheet="Employees",
                target_row=1,
                target_id="EMP-0001",
                raw="EMP-0001",
            ),
        ),
        (),
        get_registry(),
    )
    managers = {
        row.source_identifier: next(field.value for field in row.fields if field.name == "manager_id")
        for row in plan.rows
    }

    assert managers == {"EMP-0001": None, "EMP-0002": "EMP-0001"}
    assert plan.ready_to_commit


def test_parent_rejection_blocks_the_whole_plan():
    plan = build_preview(
        (
            _sheet("Expenses", "expense_claim", ["claim_id", "employee_id", "amount"], [["EXP-1", "EMP-1", "nope"]]),
            _sheet(
                "Approvals",
                "approval",
                ["approval_id", "expense_claim_id", "approver_id"],
                [["APR-1", "EXP-1", "EMP-1"]],
            ),
        ),
        (
            _map("Expenses", "claim_id", "expense_claim", "expense_claim_id"),
            _map("Expenses", "employee_id", "expense_claim", "employee_id"),
            _map("Expenses", "amount", "expense_claim", "amount"),
            _map("Approvals", "approval_id", "approval", "approval_id"),
            _map("Approvals", "expense_claim_id", "approval", "expense_claim_id"),
            _map("Approvals", "approver_id", "approval", "approver_employee_id"),
        ),
        (
            _link(
                "Expenses",
                1,
                "employee_id",
                "resolved",
                target_sheet="Employees",
                target_row=1,
                target_id="EMP-1",
                target_entity="employee",
                raw="EMP-1",
            ),
            _link(
                "Approvals",
                1,
                "expense_claim_id",
                "resolved",
                target_sheet="Expenses",
                target_row=1,
                target_id="EXP-1",
                target_entity="expense_claim",
                raw="EXP-1",
            ),
            _link(
                "Approvals",
                1,
                "approver_employee_id",
                "resolved",
                target_sheet="Employees",
                target_row=1,
                target_id="EMP-1",
                target_entity="employee",
                raw="EMP-1",
            ),
        ),
        (),
        get_registry(),
    )
    approval = next(row for row in plan.rows if row.entity_type == "approval")

    assert any(issue.code == "invalid_decimal" for issue in plan.issues)
    assert any(issue.code == "parent_rejected" and issue.sheet_name == "Approvals" for issue in plan.issues)
    assert approval.proposed_action == "reject"
    assert plan.records_to_insert == ()


def test_content_hash_is_stable_and_changes_with_the_raw_value():
    sheets = (
        _sheet("Employees", "employee", ["employee_id"], [["EMP-0001"]]),
    )
    mappings = (_map("Employees", "employee_id", "employee", "employee_id"),)
    first = build_preview(sheets, mappings, (), (), get_registry())
    second = build_preview(sheets, mappings, (), (), get_registry())
    changed = build_preview(
        (_sheet("Employees", "employee", ["employee_id"], [["EMP-0002"]]),),
        mappings,
        (),
        (),
        get_registry(),
    )

    assert first.content_hash == second.content_hash
    assert changed.content_hash != first.content_hash


def test_dependency_cycle_is_blocking_without_calling_the_resolver():
    plan = build_preview(
        (_sheet("Employees", "employee", ["employee_id"], [["EMP-0001"]]),),
        (_map("Employees", "employee_id", "employee", "employee_id"),),
        (),
        (),
        get_registry(),
        entity_cycles=(("vendor", "vendor_ticket"),),
        blocked_entities=("approval",),
    )

    assert any(issue.code == "entity_dependency_unresolvable" for issue in plan.issues)
    assert plan.rows[0].proposed_action == "insert"
    assert plan.records_to_insert == ()


def test_unclassified_sheet_is_skipped_and_existing_identifiers_reject_the_row():
    plan = build_preview(
        (
            _sheet("Employees", "employee", ["employee_id"], [["EMP-0001"]]),
            _sheet("Department_Leadership", None, ["department"], [["Finance"]]),
        ),
        (_map("Employees", "employee_id", "employee", "employee_id"),),
        (),
        (
            ResolvedIssue(
                severity="warning",
                code="manager_level_inversion",
                message="kept",
                sheet_name="Employees",
                source_row=1,
                field_name="manager_id",
            ),
        ),
        get_registry(),
        {"employee": {"EMP-0001"}},
    )

    assert "Department_Leadership" in plan.skipped_sheets
    assert any(issue.code == "sheet_skipped" for issue in plan.issues)
    assert any(issue.code == "identifier_already_exists" for issue in plan.issues)
    assert plan.rows[0].row_outcome == "error"
    assert plan.warning_count == 2
    assert plan.records_to_insert == ()


def test_missing_link_and_unmapped_required_field_are_ingestion_errors():
    unmapped = build_preview(
        (_sheet("HR", "hr_request", ["hr_request_id"], [["HR-1"]]),),
        (_map("HR", "hr_request_id", "hr_request", "hr_request_id"),),
        (),
        (),
        get_registry(),
    )
    missing = build_preview(
        (_sheet("HR", "hr_request", ["hr_request_id", "employee_id"], [["HR-1", "EMP-1"]]),),
        (
            _map("HR", "hr_request_id", "hr_request", "hr_request_id"),
            _map("HR", "employee_id", "hr_request", "employee_id"),
        ),
        (),
        (),
        get_registry(),
    )

    assert any(
        issue.code == "unmapped_required_field" and issue.field_name == "employee_id"
        for issue in unmapped.issues
    )
    assert any(issue.code == "resolution_link_missing" for issue in missing.issues)
    assert unmapped.ready_to_commit is False
    assert missing.ready_to_commit is False


def test_omitted_optional_reference_warns_and_a_required_field_stays_missing():
    omitted = build_preview(
        (_sheet("People", "employee", ["employee_id", "manager_id"], [["E1", "E9"]]),),
        (
            _map("People", "employee_id", "employee", "employee_id"),
            _map("People", "manager_id", "employee", "manager_id"),
        ),
        (),
        (),
        get_registry(),
        omitted_optional_fields=frozenset({("employee", "manager_id")}),
    )
    required = build_preview(
        (_sheet("HR", "hr_request", ["hr_request_id", "employee_id"], [["R1", "E9"]]),),
        (
            _map("HR", "hr_request_id", "hr_request", "hr_request_id"),
            _map("HR", "employee_id", "hr_request", "employee_id"),
        ),
        (),
        (),
        get_registry(),
        omitted_optional_fields=frozenset({("hr_request", "employee_id")}),
    )

    manager = next(field for field in omitted.rows[0].fields if field.name == "manager_id")
    assert manager.value is None
    assert any(issue.code == "relationship_omitted" and issue.severity == "warning" for issue in omitted.issues)
    assert not any(issue.code == "resolution_link_missing" for issue in omitted.issues)
    assert omitted.ready_to_commit is True
    assert any(issue.code == "resolution_link_missing" for issue in required.issues)
    assert not any(issue.code == "relationship_omitted" for issue in required.issues)
    assert required.ready_to_commit is False
