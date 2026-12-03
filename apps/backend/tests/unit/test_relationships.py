"""Relationship resolution without a database.

The mapping package is not imported. Ranks and overlap hints do not decide
whether a reference resolves.
"""

import ast
from pathlib import Path

import pytest

from relay.ingestion.discover import discover_table
from relay.ingestion.parse import parse_xlsx_bytes
from relay.ingestion.relationships import resolve_relationships
from relay.registry.catalog import JOB_LEVELS, get_registry
from relay.registry.types import (
    CanonicalEntity,
    CanonicalField,
    Cardinality,
    DanglingPolicy,
    FieldType,
    IdentifierRole,
    Registry,
    Relationship,
)
from relay.schemas.relationships import CandidateEvidence, ConfirmedField, SourceSheet

RESOLVER = Path(__file__).resolve().parents[2] / "src" / "relay" / "ingestion" / "relationships.py"
SAMPLE = Path(__file__).resolve().parents[2] / "sample_data" / "Nexora_Relay_Operational_Data_v2.xlsx"


def test_resolver_module_does_not_import_mapping_or_a_database():
    tree = ast.parse(RESOLVER.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    lowered = [name.lower() for name in imported]
    assert not any("mapping" in name for name in lowered)
    assert not any(name in {"sqlalchemy", "fastapi", "psycopg", "openai"} for name in lowered)


def test_import_order_places_parents_before_dependents():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id",), (("E1",),)),
            _sheet(
                "Claims",
                "expense_claim",
                ("expense_claim_id", "employee_id"),
                (("C1", "E1"),),
            ),
            _sheet(
                "Approvals",
                "approval",
                ("approval_id", "expense_claim_id", "approver_employee_id"),
                (("A1", "C1", "E1"),),
            ),
        ),
        (
            _map("People", "employee", "employee_id", "employee_id"),
            _map("Claims", "expense_claim", "expense_claim_id", "expense_claim_id"),
            _map("Claims", "expense_claim", "employee_id", "employee_id"),
            _map("Approvals", "approval", "approval_id", "approval_id"),
            _map("Approvals", "approval", "expense_claim_id", "expense_claim_id"),
            _map("Approvals", "approval", "approver_employee_id", "approver_employee_id"),
        ),
        get_registry(),
    )

    assert result.dependency_order == ("employee", "expense_claim", "approval")
    assert result.self_references == ()
    assert result.entity_cycles == ()
    assert result.blocking_count == 0


def test_both_parents_precede_a_child():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id",), (("E1",),)),
            _sheet("Suppliers", "vendor", ("vendor_id",), (("V1",),)),
            _sheet(
                "Tickets",
                "vendor_ticket",
                ("vendor_ticket_id", "vendor_id", "assignee_employee_id"),
                (("T1", "V1", "E1"),),
            ),
        ),
        (
            _map("People", "employee", "employee_id", "employee_id"),
            _map("Suppliers", "vendor", "vendor_id", "vendor_id"),
            _map("Tickets", "vendor_ticket", "vendor_ticket_id", "vendor_ticket_id"),
            _map("Tickets", "vendor_ticket", "vendor_id", "vendor_id"),
            _map("Tickets", "vendor_ticket", "assignee_employee_id", "assignee_employee_id"),
        ),
        get_registry(),
    )
    order = result.dependency_order

    assert order.index("employee") < order.index("vendor_ticket")
    assert order.index("vendor") < order.index("vendor_ticket")


def test_resolved_missing_empty_and_absent_references():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id", "manager_id"), (("E1", ""), ("E2", "E9"))),
            _sheet("Claims", "expense_claim", ("expense_claim_id", "employee_id"), (("C1", "E1"), ("C2", ""))),
            _sheet("Payments", "payment", ("payment_id", "invoice_id"), (("P1", "INV-1"),)),
        ),
        (
            _map("People", "employee", "employee_id", "employee_id"),
            _map("People", "employee", "manager_id", "manager_id"),
            _map("Claims", "expense_claim", "expense_claim_id", "expense_claim_id"),
            _map("Claims", "expense_claim", "employee_id", "employee_id"),
            _map("Payments", "payment", "payment_id", "payment_id"),
            _map("Payments", "payment", "invoice_id", "invoice_id"),
        ),
        get_registry(),
    )
    claims = [link for link in result.links if link.sheet_name == "Claims"]
    managers = [link for link in result.links if link.canonical_field == "manager_id"]

    assert claims[0].status == "resolved"
    assert claims[0].target_source_identifier == "E1"
    assert claims[0].reference_value == "E1"
    assert claims[1].status == "empty"
    assert claims[1].source_identifier == "C2"
    empty = _one(result, "empty_reference")
    assert empty.source_row == claims[1].source_row
    assert empty.severity == "error"
    assert managers[0].status == "empty"
    assert "empty_reference" not in {issue.code for issue in result.issues if issue.source_row == managers[0].source_row and issue.field_name == "manager_id"}
    assert managers[1].status == "missing"
    assert _one(result, "missing_reference").severity == "warning"
    payment = next(link for link in result.links if link.canonical_field == "invoice_id")
    assert payment.status == "target_absent"
    assert _one(result, "reference_target_not_in_dataset").severity == "error"
    assert result.resolved_count == 1


def test_duplicate_identifiers_are_ambiguous_and_rows_are_kept():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id",), (("E2",), ("E2",))),
            _sheet("Claims", "expense_claim", ("expense_claim_id", "employee_id"), (("C1", "E2"),)),
        ),
        (
            _map("People", "employee", "employee_id", "employee_id"),
            _map("Claims", "expense_claim", "expense_claim_id", "expense_claim_id"),
            _map("Claims", "expense_claim", "employee_id", "employee_id"),
        ),
        get_registry(),
    )
    duplicates = [issue for issue in result.issues if issue.code == "duplicate_source_identifier"]
    link = next(link for link in result.links if link.canonical_field == "employee_id")

    assert len(duplicates) == 2
    assert {issue.source_row for issue in duplicates} == {1, 2}
    assert link.status == "ambiguous"
    assert link.target_sheet is None
    assert _one(result, "ambiguous_reference").severity == "error"


def test_same_identifier_text_on_two_entities_is_not_a_conflict():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id",), (("E1",),)),
            _sheet("Bills", "invoice", ("invoice_id", "client_id"), (("E1", "K1"),)),
            _sheet("Accounts", "client", ("client_id",), (("K1",),)),
            _sheet("Claims", "expense_claim", ("expense_claim_id", "employee_id"), (("C1", "E1"),)),
        ),
        (
            _map("People", "employee", "employee_id", "employee_id"),
            _map("Bills", "invoice", "invoice_id", "invoice_id"),
            _map("Bills", "invoice", "client_id", "client_id"),
            _map("Accounts", "client", "client_id", "client_id"),
            _map("Claims", "expense_claim", "expense_claim_id", "expense_claim_id"),
            _map("Claims", "expense_claim", "employee_id", "employee_id"),
        ),
        get_registry(),
    )
    invoice = next(link for link in result.links if link.source_entity == "invoice")
    claim = next(link for link in result.links if link.source_entity == "expense_claim")

    assert invoice.status == "resolved"
    assert invoice.target_entity == "client"
    assert claim.status == "resolved"
    assert claim.target_entity == "employee"
    assert "duplicate_source_identifier" not in {issue.code for issue in result.issues}


def test_sheet_order_does_not_change_outcomes():
    sheets = (
        _sheet("Claims", "expense_claim", ("expense_claim_id", "employee_id"), (("C1", "E1"),)),
        _sheet("People", "employee", ("employee_id",), (("E1",),)),
    )
    mappings = (
        _map("Claims", "expense_claim", "expense_claim_id", "expense_claim_id"),
        _map("Claims", "expense_claim", "employee_id", "employee_id"),
        _map("People", "employee", "employee_id", "employee_id"),
    )

    forward = resolve_relationships(sheets, mappings, get_registry())
    backward = resolve_relationships(tuple(reversed(sheets)), mappings, get_registry())

    assert [(link.status, link.target_source_identifier) for link in forward.links] == [
        (link.status, link.target_source_identifier) for link in backward.links
    ]


def test_overlap_candidate_does_not_resolve_a_missing_reference():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id",), (("E1",), ("E2",), ("E3",))),
            _sheet("Claims", "expense_claim", ("expense_claim_id", "employee_id"), (("C1", "E9"),)),
        ),
        (
            _map("People", "employee", "employee_id", "employee_id"),
            _map("Claims", "expense_claim", "expense_claim_id", "expense_claim_id"),
            _map("Claims", "expense_claim", "employee_id", "employee_id"),
        ),
        get_registry(),
        candidates=(
            CandidateEvidence(
                left_sheet="Claims",
                left_column="employee_id",
                right_sheet="People",
                right_column="employee_id",
                overlap_count=3,
                left_coverage=1,
                right_coverage=1,
            ),
        ),
    )
    link = result.links[0]

    assert link.status == "missing"
    assert link.evidence is not None
    assert link.evidence["right_column"] == "employee_id"


def test_self_management_and_a_three_employee_cycle_are_record_errors():
    self_managed = resolve_relationships(
        (_sheet("People", "employee", ("employee_id", "manager_id"), (("E1", "E1"),)),),
        (
            _map("People", "employee", "employee_id", "employee_id"),
            _map("People", "employee", "manager_id", "manager_id"),
        ),
        get_registry(),
    )
    cycled = resolve_relationships(
        (
            _sheet(
                "People",
                "employee",
                ("employee_id", "manager_id"),
                (("E1", "E2"), ("E2", "E3"), ("E3", "E1")),
            ),
            _sheet("Claims", "expense_claim", ("expense_claim_id", "employee_id"), (("C1", "E1"),)),
        ),
        (
            _map("People", "employee", "employee_id", "employee_id"),
            _map("People", "employee", "manager_id", "manager_id"),
            _map("Claims", "expense_claim", "expense_claim_id", "expense_claim_id"),
            _map("Claims", "expense_claim", "employee_id", "employee_id"),
        ),
        get_registry(),
    )

    assert self_managed.links[0].status == "resolved"
    assert self_managed.links[0].target_source_row == self_managed.links[0].source_row
    assert [issue.code for issue in self_managed.issues] == ["manager_cycle"]
    assert self_managed.entity_cycles == ()
    assert len([issue for issue in cycled.issues if issue.code == "manager_cycle"]) == 3
    assert cycled.entity_cycles == ()
    assert cycled.dependency_order.index("employee") < cycled.dependency_order.index("expense_claim")
    assert "employee.manager_id" in cycled.self_references


def test_entity_cycles_exclude_downstream_entities_and_manager_loops():
    registry = _cycle_registry()
    result = resolve_relationships(
        (
            _sheet("Clients", "client", ("client_id",), (("K1",),)),
            _sheet("Invoices", "invoice", ("invoice_id", "payment_id"), (("I1", "P1"),)),
            _sheet("Payments", "payment", ("payment_id", "invoice_id"), (("P1", "I1"),)),
            _sheet("Refunds", "refund", ("refund_id", "payment_id"), (("R1", "P1"),)),
        ),
        (
            _map("Clients", "client", "client_id", "client_id"),
            _map("Invoices", "invoice", "invoice_id", "invoice_id"),
            _map("Invoices", "invoice", "payment_id", "payment_id"),
            _map("Payments", "payment", "payment_id", "payment_id"),
            _map("Payments", "payment", "invoice_id", "invoice_id"),
            _map("Refunds", "refund", "refund_id", "refund_id"),
            _map("Refunds", "refund", "payment_id", "payment_id"),
        ),
        registry,
    )

    assert result.entity_cycles == (("invoice", "payment"),)
    assert result.blocked_entities == ("refund",)
    assert result.dependency_order == ("client",)
    assert "manager_cycle" not in {issue.code for issue in result.issues}
    assert _one(result, "cyclic_entity_dependency").message.startswith("Entities invoice, payment")
    assert _one(result, "entity_dependency_blocked").target_entity == "refund"


def test_level_direction_and_department_leadership():
    aligned = resolve_relationships(
        (
            _sheet(
                "People",
                "employee",
                ("employee_id", "manager_id", "job_level", "department", "is_department_leader"),
                (("E1", "", "L1", "Finance", "yes"), ("E2", "E1", "L4", "Finance", "no")),
            ),
        ),
        _people_maps(),
        get_registry(),
    )
    inverted = resolve_relationships(
        (
            _sheet(
                "People",
                "employee",
                ("employee_id", "manager_id", "job_level", "department", "is_department_leader"),
                (
                    ("E1", "", "L4", "", "true"),
                    ("E2", "E1", "L1", "Finance", "yes"),
                    ("E3", "", "L2", "Finance", "yes"),
                ),
            ),
        ),
        _people_maps(),
        get_registry(),
    )

    assert JOB_LEVELS[0] == "L1"
    assert JOB_LEVELS[-1] == "L10"
    assert "manager_level_inversion" not in {issue.code for issue in aligned.issues}
    inversion = _one(inverted, "manager_level_inversion")
    assert inversion.severity == "warning"
    assert "L1 is the most senior" in inversion.message
    assert _one(inverted, "department_leader_missing_department").severity == "error"
    assert len([issue for issue in inverted.issues if issue.code == "multiple_department_leaders"]) == 2


def test_unparseable_level_and_boolean_skip_the_hierarchy_rules():
    result = resolve_relationships(
        (
            _sheet(
                "People",
                "employee",
                ("employee_id", "manager_id", "job_level", "department", "is_department_leader"),
                (("E1", "", "chief", "Finance", "maybe"), ("E2", "E1", "L2", "Finance", "no")),
            ),
        ),
        _people_maps(),
        get_registry(),
    )

    assert "manager_level_inversion" not in {issue.code for issue in result.issues}
    assert "department_leader_missing_department" not in {issue.code for issue in result.issues}
    assert result.links[1].status == "resolved"


def test_required_formula_blank_keeps_the_row_and_explains_the_blank():
    result = resolve_relationships(
        (
            SourceSheet(
                name="Claims",
                classified_entity="expense_claim",
                headers=("expense_claim_id", "employee_id"),
                rows=(("C1", ""),),
                source_rows=(2,),
                formula_cells=frozenset({(2, 1)}),
            ),
        ),
        (
            _map("Claims", "expense_claim", "expense_claim_id", "expense_claim_id"),
            _map("Claims", "expense_claim", "employee_id", "employee_id"),
        ),
        get_registry(),
    )

    issue = _one(result, "empty_reference")
    assert result.links[0].reference_value == ""
    assert "formula" in issue.message
    assert issue.source_row == 2


def test_nexora_hierarchy_reports_59_inversions_without_changing_seniority():
    if not SAMPLE.is_file():
        pytest.skip("sample workbook is not in sample_data")
    tables = parse_xlsx_bytes(SAMPLE.read_bytes())
    employees = next(discover_table(table) for table in tables if table.name == "Employees")
    assert employees is not None
    headers = employees.headers
    result = resolve_relationships(
        (
            SourceSheet(
                name=employees.name,
                classified_entity="employee",
                headers=headers,
                rows=employees.rows,
                source_rows=employees.source_rows,
            ),
        ),
        (
            _map("Employees", "employee", "employee_id", "employee_id"),
            _map("Employees", "employee", "manager_id", "manager_id"),
            _map("Employees", "employee", "job_level", "job_level"),
        ),
        get_registry(),
    )
    inversions = [issue for issue in result.issues if issue.code == "manager_level_inversion"]
    root = next(link for link in result.links if link.source_identifier == "EMP-0001")
    pair = next(issue for issue in inversions if issue.target_identifier == "EMP-0001" and "EMP-0002" in issue.message)

    assert get_registry().entity_for("employee").rules
    assert "L1 is the most senior" in get_registry().entity_for("employee").rules[1].description
    assert JOB_LEVELS[0] == "L1" and JOB_LEVELS[-1] == "L10"
    assert sum(link.status == "resolved" for link in result.links) == 59
    assert root.status == "empty"
    assert len(inversions) == 59
    assert pair.severity == "warning"
    assert "manager_cycle" not in {issue.code for issue in result.issues}


def _cycle_registry() -> Registry:
    return Registry(
        version="test",
        entities=(
            _entity("client", "client_id", ()),
            _entity("invoice", "invoice_id", (("payment_id", "payment"),)),
            _entity("payment", "payment_id", (("invoice_id", "invoice"),)),
            _entity("refund", "refund_id", (("payment_id", "payment"),)),
        ),
    )


def _entity(key: str, primary: str, refs: tuple[tuple[str, str], ...]) -> CanonicalEntity:
    fields = [
        CanonicalField(
            name=primary,
            data_type=FieldType.STRING,
            required=True,
            identifier_role=IdentifierRole.PRIMARY,
        )
    ]
    relationships = []
    for name, target in refs:
        fields.append(
            CanonicalField(
                name=name,
                data_type=FieldType.REF,
                required=True,
                ref_target=target,
            )
        )
        relationships.append(
            Relationship(
                field=name,
                target_entity=target,
                cardinality=Cardinality.MANY_TO_ONE,
                dangling=DanglingPolicy.ERROR,
            )
        )
    return CanonicalEntity(key=key, fields=tuple(fields), relationships=tuple(relationships))


def _sheet(
    name: str,
    entity: str,
    headers: tuple[str, ...],
    rows: tuple[tuple[str, ...], ...],
) -> SourceSheet:
    return SourceSheet(
        name=name,
        classified_entity=entity,
        headers=headers,
        rows=rows,
        source_rows=tuple(range(1, len(rows) + 1)),
    )


def _map(sheet: str, entity: str, source: str, canonical: str) -> ConfirmedField:
    return ConfirmedField(
        sheet_name=sheet,
        source_field=source,
        canonical_entity=entity,
        canonical_field=canonical,
        disposition="map",
    )


def _people_maps() -> tuple[ConfirmedField, ...]:
    return tuple(
        _map("People", "employee", name, name)
        for name in (
            "employee_id",
            "manager_id",
            "job_level",
            "department",
            "is_department_leader",
        )
    )


def _one(result, code: str):
    matches = [issue for issue in result.issues if issue.code == code]
    assert len(matches) == 1, matches
    return matches[0]
