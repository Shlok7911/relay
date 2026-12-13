"""Resolver behavior when relationship specs replace the registry walk."""

from relay.ingestion.relationships import resolve_relationships
from relay.registry.catalog import get_registry
from relay.schemas.relationships import CandidateEvidence, ConfirmedField, RelationshipSpec, SourceSheet

_STATUSES = {"resolved", "missing", "ambiguous", "empty", "target_absent"}


def test_many_to_one_hr_spec_resolves_on_the_request_row():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id",), (("E1",),)),
            _sheet("Requests", "hr_request", ("hr_request_id", "employee_id"), (("R1", "E1"), ("R2", "E1"))),
        ),
        _maps(),
        get_registry(),
        relationship_specs=(_hr_spec("many_to_one"),),
    )

    assert [link.status for link in result.links] == ["resolved", "resolved"]
    assert {link.sheet_name for link in result.links} == {"Requests"}
    assert {link.source_entity for link in result.links} == {"hr_request"}
    assert {link.canonical_field for link in result.links} == {"employee_id"}
    assert {link.target_source_identifier for link in result.links} == {"E1"}
    assert not any(issue.code == "cardinality_violation" for issue in result.issues)
    assert result.dependency_order.index("employee") < result.dependency_order.index("hr_request")


def test_one_to_many_spec_resolves_cells_on_the_foreign_key_entity():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id",), (("E1",),)),
            _sheet("Requests", "hr_request", ("hr_request_id", "employee_id"), (("R1", "E1"),)),
        ),
        _maps(),
        get_registry(),
        relationship_specs=(
            RelationshipSpec(
                fk_entity="hr_request",
                fk_field="employee_id",
                referenced_entity="employee",
                referenced_field="employee_id",
                cardinality="one_to_many",
                dangling="error",
            ),
        ),
    )

    assert len(result.links) == 1
    link = result.links[0]
    assert link.sheet_name == "Requests"
    assert link.source_entity == "hr_request"
    assert link.canonical_field == "employee_id"
    assert link.target_entity == "employee"
    assert link.status == "resolved"
    assert link.target_source_identifier == "E1"
    assert all(item.sheet_name != "People" for item in result.links)
    assert result.dependency_order.index("employee") < result.dependency_order.index("hr_request")
    assert result.self_references == ()


def test_one_to_one_duplicate_tokens_emit_cardinality_violation_without_a_new_status():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id",), (("E1",),)),
            _sheet(
                "Requests",
                "hr_request",
                ("hr_request_id", "employee_id"),
                (("R1", "E1"), ("R2", "E1 ")),
            ),
        ),
        _maps(),
        get_registry(),
        relationship_specs=(_hr_spec("one_to_one"),),
    )

    assert [link.status for link in result.links] == ["resolved", "resolved"]
    assert {link.status for link in result.links} <= _STATUSES
    violations = [issue for issue in result.issues if issue.code == "cardinality_violation"]
    assert len(violations) == 2
    assert {issue.severity for issue in violations} == {"error"}
    assert {issue.target_identifier for issue in violations} == {"E1"}
    assert result.blocking_count >= 2


def test_overlap_evidence_does_not_satisfy_an_unmatched_spec_token():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id",), (("E1",), ("E2",), ("E3",))),
            _sheet("Requests", "hr_request", ("hr_request_id", "employee_id"), (("R1", "E9"),)),
        ),
        _maps(),
        get_registry(),
        candidates=(
            CandidateEvidence(
                left_sheet="Requests",
                left_column="employee_id",
                right_sheet="People",
                right_column="employee_id",
                overlap_count=3,
                left_coverage=1,
                right_coverage=1,
            ),
        ),
        relationship_specs=(_hr_spec("many_to_one"),),
    )

    assert len(result.links) == 1
    assert result.links[0].status == "missing"
    assert result.links[0].evidence is not None
    assert result.links[0].target_sheet is None
    assert any(issue.code == "missing_reference" for issue in result.issues)


def test_ambiguous_target_identifiers_do_not_select_a_parent():
    result = resolve_relationships(
        (
            _sheet("People", "employee", ("employee_id",), (("E1",), ("E1",))),
            _sheet("Requests", "hr_request", ("hr_request_id", "employee_id"), (("R1", "E1"),)),
        ),
        _maps(),
        get_registry(),
        relationship_specs=(_hr_spec("many_to_one"),),
    )

    assert len(result.links) == 1
    link = result.links[0]
    assert link.status == "ambiguous"
    assert link.target_sheet is None
    assert link.target_source_row is None
    assert link.target_source_identifier is None
    assert any(issue.code == "ambiguous_reference" and issue.severity == "error" for issue in result.issues)


def test_spec_for_manager_still_reports_a_cycle():
    result = resolve_relationships(
        (_sheet("People", "employee", ("employee_id", "manager_id"), (("E1", "E1"),)),),
        (
            _map("People", "employee", "employee_id"),
            _map("People", "employee", "manager_id"),
        ),
        get_registry(),
        relationship_specs=(
            RelationshipSpec(
                fk_entity="employee",
                fk_field="manager_id",
                referenced_entity="employee",
                referenced_field="employee_id",
                cardinality="many_to_one",
                dangling="warning",
            ),
        ),
    )

    assert result.links[0].status == "resolved"
    assert any(issue.code == "manager_cycle" for issue in result.issues)
    assert "employee.manager_id" in result.self_references


def _hr_spec(cardinality: str) -> RelationshipSpec:
    return RelationshipSpec(
        fk_entity="hr_request",
        fk_field="employee_id",
        referenced_entity="employee",
        referenced_field="employee_id",
        cardinality=cardinality,
        dangling="error",
    )


def _maps() -> tuple[ConfirmedField, ...]:
    return (
        _map("People", "employee", "employee_id"),
        _map("Requests", "hr_request", "hr_request_id"),
        _map("Requests", "hr_request", "employee_id"),
    )


def _map(sheet: str, entity: str, field: str) -> ConfirmedField:
    return ConfirmedField(
        sheet_name=sheet,
        source_field=field,
        canonical_entity=entity,
        canonical_field=field,
        disposition="map",
    )


def _sheet(name: str, entity: str, headers: tuple[str, ...], rows: tuple[tuple[str, ...], ...]) -> SourceSheet:
    return SourceSheet(
        name=name,
        classified_entity=entity,
        headers=headers,
        rows=rows,
        source_rows=tuple(range(1, len(rows) + 1)),
    )
