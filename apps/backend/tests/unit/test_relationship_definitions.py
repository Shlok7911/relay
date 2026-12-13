"""Detection merge for one confirmed job. No route and no resolver."""

import os
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from relay.core.config import get_settings
from relay.ingestion.relationship_definitions import (
    DefinitionWrite,
    RelationshipDefinitionError,
    RelationshipDetectionError,
    create_relationship_definition,
    delete_relationship_definition,
    detect_relationships,
    recompute_relationship_validation,
    update_relationship_definition,
)
from relay.models import (
    Base,
    ColumnProfile,
    ColumnRelationshipCandidate,
    DatasetSheet,
    FieldMapping,
    ImportJob,
    ImportRelationshipDefinition,
    ImportRelationshipDetection,
    MappingProfile,
    RelationshipResolution,
    SchemaVersion,
    UploadedDataset,
    Workspace,
)
from relay.models.enums import (
    CandidateKind,
    FieldDisposition,
    ImportJobStatus,
    MappingOrigin,
    MappingProfileStatus,
    RelationshipCardinality,
    RelationshipConfirmation,
    RelationshipDangling,
    RelationshipDefinitionOrigin,
    RelationshipDefinitionRole,
    RelationshipDefinitionStatus,
)
from relay.registry.catalog import SCHEMA_VERSION, get_registry
from relay.registry.snapshot import registry_document

BACKEND_ROOT = Path(__file__).resolve().parents[2]
SHA = "ab" * 32


def _load_backend_env() -> None:
    env_path = BACKEND_ROOT / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())
    get_settings.cache_clear()


@pytest.fixture
def session() -> Iterator[Session]:
    _load_backend_env()
    admin = create_engine(get_settings().database_url, pool_pre_ping=True, poolclass=NullPool)
    try:
        with admin.connect() as probe:
            probe.execute(text("SELECT 1"))
    except OperationalError as exc:
        admin.dispose()
        pytest.skip(f"database is not reachable: {exc}")

    schema = "relay_m2_" + uuid4().hex
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        poolclass=NullPool,
    ).execution_options(schema_translate_map={None: schema})
    Base.metadata.create_all(engine)
    db = Session(engine, autoflush=False, expire_on_commit=False)
    try:
        yield db
    finally:
        db.close()
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        admin.dispose()


def test_certain_hr_request_is_many_to_one_and_trusted(session: Session):
    job = _job(
        session,
        sheets=(("Requests", "hr_request"), ("People", "employee")),
        maps=(
            ("Requests", "Employee Id", "hr_request", "hr_request_id"),
            ("Requests", "Employee", "hr_request", "employee_id"),
            ("People", "Employee Id", "employee", "employee_id"),
        ),
    )

    first = detect_relationships(session, job.workspace_id, job.job_id)
    second = detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    edge = _by_fk(rows, "hr_request", "employee_id")

    assert first.detection_id == second.detection_id
    assert _count(session, ImportRelationshipDetection) == 1
    assert _count(session, RelationshipResolution) == 0
    assert len(rows) == 1
    assert edge.id is not None
    assert _value(edge.role) == "direct"
    assert _value(edge.cardinality) == "many_to_one"
    assert edge.source_entity == "hr_request"
    assert edge.source_field == "employee_id"
    assert edge.target_entity == "employee"
    assert edge.target_field == "employee_id"
    assert edge.fk_entity == "hr_request"
    assert edge.referenced_entity == "employee"
    assert edge.referenced_field == "employee_id"
    assert _value(edge.status) == "trusted"
    assert _value(edge.origin) == "registry"
    assert _value(edge.confirmed_by) == "system"
    assert edge.user_modified is False
    assert edge.review_required is False
    assert _value(edge.dangling) == "error"
    assert edge.evidence["registry_match"] is True
    assert edge.evidence["foreign_key"] == "fk_hr_requests_employee_workspace_employees"
    assert edge.evidence["unique_constraint"] is None
    assert edge.evidence["profile"] is None
    assert edge.validation == {"valid": True, "issues": []}
    assert _value(edge.cardinality) != "one_to_one"
    assert _value(edge.cardinality) != "one_to_many"


def test_manager_stays_many_to_one_when_the_sample_is_unique(session: Session):
    job = _job(
        session,
        sheets=(("People", "employee"),),
        maps=(
            ("People", "Employee Id", "employee", "employee_id"),
            ("People", "Manager Id", "employee", "manager_id"),
        ),
        profiles=(("People", "Manager Id", 1.0),),
    )

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    edge = _by_fk(rows, "employee", "manager_id")

    assert len(rows) == 1
    assert _value(edge.cardinality) == "many_to_one"
    assert _value(edge.status) == "trusted"
    assert edge.source_entity == "employee"
    assert edge.source_field == "manager_id"
    assert edge.target_field == "employee_id"
    assert edge.evidence["foreign_key"] == "fk_employees_manager_workspace_employees"
    assert all(_value(row.cardinality) != "one_to_one" for row in rows)


def test_profile_overlap_without_a_registry_ref_inserts_nothing(session: Session):
    job = _job(
        session,
        sheets=(("People", "employee"), ("Vendors", "vendor")),
        maps=(
            ("People", "Full Name", "employee", "full_name"),
            ("Vendors", "Vendor Id", "vendor", "vendor_id"),
        ),
        candidates=(
            ("People", "Full Name", "Vendors", "vendor_id", 5, 0.9, 0.8),
        ),
    )

    detect_relationships(session, job.workspace_id, job.job_id)

    assert _definitions(session, job.job_id) == []
    assert _count(session, ImportRelationshipDetection) == 1


def test_unique_profile_overlap_is_suggested_not_trusted(session: Session):
    job = _job(
        session,
        sheets=(("Tickets", "vendor_ticket"), ("People", "employee")),
        maps=(
            ("Tickets", "Ticket Id", "vendor_ticket", "vendor_ticket_id"),
            ("People", "Employee Id", "employee", "employee_id"),
        ),
        candidates=(
            ("Tickets", "Assignee", "People", "employee_id", 4, 0.91, 0.5),
        ),
    )

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    edge = _by_fk(rows, "vendor_ticket", "assignee_employee_id")

    assert len(rows) == 1
    assert _value(edge.status) == "suggested"
    assert _value(edge.origin) == "profile"
    assert edge.confirmed_by is None
    assert edge.review_required is True
    assert _value(edge.cardinality) == "many_to_one"
    assert edge.referenced_entity == "employee"
    assert edge.referenced_field == "employee_id"
    assert edge.evidence["profile"]["left_column"] == "Assignee"
    assert edge.evidence["profile"]["kind"] == "identifier_reference"
    assert edge.evidence["foreign_key"] == "fk_vendor_tickets_assignee_workspace_employees"


def test_ambiguous_multi_ref_overlap_is_suggested_profile(session: Session):
    job = _job(
        session,
        sheets=(
            ("Tickets", "vendor_ticket"),
            ("People", "employee"),
            ("Vendors", "vendor"),
        ),
        maps=(
            ("Tickets", "Ticket Id", "vendor_ticket", "vendor_ticket_id"),
            ("People", "Employee Id", "employee", "employee_id"),
            ("Vendors", "Vendor Id", "vendor", "vendor_id"),
        ),
        candidates=(
            ("Tickets", "Party", "People", "employee_id", 6, 0.92, 0.4),
            ("Tickets", "Party", "Vendors", "vendor_id", 5, 0.88, 0.7),
        ),
    )

    detect_relationships(session, job.workspace_id, job.job_id)
    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    by_field = {row.fk_field: row for row in rows}

    assert set(by_field) == {"vendor_id", "assignee_employee_id"}
    assert all(_value(row.role) == "direct" for row in rows)
    assert all(_value(row.status) == "suggested" for row in rows)
    assert all(_value(row.origin) == "profile" for row in rows)
    assert all(row.confirmed_by is None for row in rows)
    assert all(_value(row.cardinality) == "many_to_one" for row in rows)
    assert all(_value(row.cardinality) != "many_to_many" for row in rows)
    assert by_field["vendor_id"].referenced_entity == "vendor"
    assert by_field["assignee_employee_id"].referenced_entity == "employee"
    assert "review required" in " ".join(by_field["vendor_id"].evidence["reasons"])


def test_second_detect_preserves_approved_user_modified_and_suggested_user(session: Session):
    job = _job(
        session,
        sheets=(
            ("Requests", "hr_request"),
            ("People", "employee"),
            ("Claims", "expense_claim"),
        ),
        maps=(
            ("Requests", "Employee", "hr_request", "employee_id"),
            ("People", "Manager Id", "employee", "manager_id"),
            ("Claims", "Employee", "expense_claim", "employee_id"),
        ),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    approved = _by_fk(_definitions(session, job.job_id), "employee", "manager_id")
    edited = _by_fk(_definitions(session, job.job_id), "hr_request", "employee_id")
    saved = _by_fk(_definitions(session, job.job_id), "expense_claim", "employee_id")
    approved_id = approved.id
    edited_id = edited.id
    saved_id = saved.id
    approved.status = RelationshipDefinitionStatus.APPROVED
    approved.confirmed_by = RelationshipConfirmation.USER
    approved.review_required = False
    approved.user_modified = False
    approved.evidence = {"sentinel": True}
    approved.validation = {
        "valid": False,
        "issues": [{"code": "stale", "severity": "error", "message": "stale"}],
    }
    _reverse_to_one_to_many(edited)
    edited.evidence = {"sentinel": True}
    edited.validation = {
        "valid": False,
        "issues": [{"code": "stale", "severity": "error", "message": "stale"}],
    }
    saved.origin = RelationshipDefinitionOrigin.USER
    saved.status = RelationshipDefinitionStatus.SUGGESTED
    saved.confirmed_by = None
    saved.review_required = True
    saved.user_modified = True
    saved.evidence = {"sentinel": True}
    saved.validation = {
        "valid": False,
        "issues": [{"code": "stale", "severity": "error", "message": "stale"}],
    }
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    approved = _by_fk(rows, "employee", "manager_id")
    edited = _by_fk(rows, "hr_request", "employee_id")
    saved = _by_fk(rows, "expense_claim", "employee_id")

    assert len(rows) == 3
    assert approved.id == approved_id
    assert _value(approved.status) == "approved"
    assert _value(approved.confirmed_by) == "user"
    assert approved.user_modified is False
    assert _value(approved.cardinality) == "many_to_one"
    assert approved.source_entity == "employee"
    assert approved.source_field == "manager_id"
    assert approved.evidence["registry_match"] is True
    assert approved.validation == {
        "valid": False,
        "issues": [{"code": "stale", "severity": "error", "message": "stale"}],
    }
    assert edited.id == edited_id
    assert _value(edited.cardinality) == "one_to_many"
    assert edited.source_entity == "employee"
    assert edited.target_entity == "hr_request"
    assert edited.fk_entity == "hr_request"
    assert edited.fk_field == "employee_id"
    assert edited.user_modified is True
    assert _value(edited.status) == "suggested"
    assert edited.confirmed_by is None
    assert edited.validation == {
        "valid": False,
        "issues": [{"code": "stale", "severity": "error", "message": "stale"}],
    }
    assert saved.id == saved_id
    assert _value(saved.origin) == "user"
    assert _value(saved.status) == "suggested"
    assert saved.confirmed_by is None
    assert saved.user_modified is True
    assert _value(saved.status) != "trusted"
    assert _value(saved.status) != "approved"
    assert saved.validation == {
        "valid": False,
        "issues": [{"code": "stale", "severity": "error", "message": "stale"}],
    }


def test_second_detect_does_not_restore_a_rejected_registry_edge(session: Session):
    job = _job(
        session,
        sheets=(("Requests", "hr_request"),),
        maps=(("Requests", "Employee", "hr_request", "employee_id"),),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    edge = _by_fk(_definitions(session, job.job_id), "hr_request", "employee_id")
    edge.status = RelationshipDefinitionStatus.REJECTED
    edge.confirmed_by = RelationshipConfirmation.USER
    edge.user_modified = True
    edge.review_required = False
    edge.evidence = {"sentinel": True}
    edge.validation = {"valid": False, "issues": [{"code": "kept", "severity": "error", "message": "kept"}]}
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    stored = _by_fk(_definitions(session, job.job_id), "hr_request", "employee_id")

    assert _value(stored.status) == "rejected"
    assert _value(stored.confirmed_by) == "user"
    assert stored.user_modified is True
    assert stored.source_entity == "hr_request"
    assert _value(stored.cardinality) == "many_to_one"
    assert stored.evidence["registry_match"] is True
    assert stored.validation["issues"] == [{"code": "kept", "severity": "error", "message": "kept"}]


def test_second_detect_refreshes_an_attached_leg_without_moving_it(session: Session):
    job = _job(
        session,
        sheets=(("Approvals", "approval"),),
        maps=(
            ("Approvals", "Claim", "approval", "expense_claim_id"),
            ("Approvals", "Approver", "approval", "approver_employee_id"),
        ),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    legs = _definitions(session, job.job_id)
    parent = _attach(
        session,
        job,
        legs,
        source_entity="employee",
        source_field="employee_id",
        target_entity="expense_claim",
        target_field="expense_claim_id",
    )
    parent_id = parent.id
    for leg in legs:
        leg.evidence = {"sentinel": True}
        leg.validation = {"valid": True, "issues": []}
    parent.validation = {"valid": True, "issues": []}
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    stored_parent = next(row for row in rows if row.id == parent_id)
    stored_legs = [row for row in rows if row.id != parent_id]

    assert _value(stored_parent.role) == "many_to_many"
    assert stored_parent.source_entity == "employee"
    assert stored_parent.target_entity == "expense_claim"
    assert stored_parent.junction_entity == "approval"
    assert stored_parent.validation == {"valid": True, "issues": []}
    assert len(stored_legs) == 2
    assert {row.fk_field for row in stored_legs} == {"expense_claim_id", "approver_employee_id"}
    for leg in stored_legs:
        assert leg.parent_definition_id == parent_id
        assert _value(leg.role) == "junction_fk"
        assert _value(leg.cardinality) == "many_to_one"
        assert _value(leg.status) == "trusted"
        assert leg.fk_entity == "approval"
        assert leg.evidence["registry_match"] is True
        assert "sentinel" not in leg.evidence
        assert leg.validation == {"valid": True, "issues": []}
    assert not any(_value(row.role) == "direct" for row in rows)


def test_user_origin_survives_when_the_pass_does_not_emit_it(session: Session):
    job = _job(
        session,
        sheets=(("Requests", "hr_request"),),
        maps=(("Requests", "Employee", "hr_request", "employee_id"),),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    kept = _user_direct(
        session,
        job,
        fk_entity="meeting",
        fk_field="client_id",
        referenced_entity="client",
        referenced_field="client_id",
        dangling=RelationshipDangling.WARNING,
    )
    kept_id = kept.id
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    stored = next(row for row in rows if row.id == kept_id)

    assert _value(stored.origin) == "user"
    assert _value(stored.status) == "suggested"
    assert stored.user_modified is True
    assert stored.evidence == {"kept": True}
    assert stored.validation == {"valid": True, "issues": [{"code": "kept", "severity": "warning", "message": "keep"}]}
    assert stored.source_entity == "meeting"
    assert _by_fk(rows, "hr_request", "employee_id").id != kept_id


def test_unmapped_trusted_direct_is_deleted_and_attached_leg_is_kept(session: Session):
    job = _job(
        session,
        sheets=(("Requests", "hr_request"), ("People", "employee"), ("Approvals", "approval")),
        maps=(
            ("Requests", "Employee", "hr_request", "employee_id"),
            ("People", "Manager Id", "employee", "manager_id"),
            ("Approvals", "Claim", "approval", "expense_claim_id"),
            ("Approvals", "Approver", "approval", "approver_employee_id"),
        ),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    _ignore(session, job.profile_id, "Requests", "Employee")
    approval_legs = [
        row
        for row in _definitions(session, job.job_id)
        if row.fk_entity == "approval"
    ]
    parent = _attach(
        session,
        job,
        approval_legs,
        source_entity="expense_claim",
        source_field="expense_claim_id",
        target_entity="employee",
        target_field="employee_id",
    )
    _ignore(session, job.profile_id, "Approvals", "Claim")
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    parent_row = next(row for row in rows if row.id == parent.id)
    claim_leg = _by_fk(rows, "approval", "expense_claim_id")
    approver_leg = _by_fk(rows, "approval", "approver_employee_id")
    manager = _by_fk(rows, "employee", "manager_id")

    assert all(row.fk_entity != "hr_request" for row in rows)
    assert _value(manager.role) == "direct"
    assert _value(manager.status) == "trusted"
    assert claim_leg.parent_definition_id == parent.id
    assert _value(claim_leg.role) == "junction_fk"
    assert approver_leg.parent_definition_id == parent.id
    assert parent_row.validation["valid"] is False
    assert claim_leg.validation["valid"] is False
    assert _codes(parent_row) == ["junction_field_missing"]
    assert "junction_field_missing" in _codes(claim_leg)
    assert approver_leg.validation == {"valid": True, "issues": []}
    assert parent_row.source_entity == "expense_claim"
    assert parent_row.target_entity == "employee"
    assert not any(
        _value(row.role) == "direct" and row.fk_field == "expense_claim_id" for row in rows
    )


def test_approval_stays_two_direct_foreign_keys(session: Session):
    job = _job(
        session,
        sheets=(("Approvals", "approval"),),
        maps=(
            ("Approvals", "Approval Id", "approval", "approval_id"),
            ("Approvals", "Claim", "approval", "expense_claim_id"),
            ("Approvals", "Approver", "approval", "approver_employee_id"),
        ),
    )

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)

    assert len(rows) == 2
    assert {_value(row.role) for row in rows} == {"direct"}
    assert {_value(row.cardinality) for row in rows} == {"many_to_one"}
    assert {_value(row.status) for row in rows} == {"trusted"}
    assert {row.fk_field for row in rows} == {"expense_claim_id", "approver_employee_id"}
    assert all(row.junction_entity is None for row in rows)
    assert all(row.parent_definition_id is None for row in rows)


def test_unassigned_sheet_produces_no_edge(session: Session):
    job = _job(
        session,
        sheets=(("Notes", None), ("People", "employee")),
        maps=(("Notes", "Employee", "hr_request", "employee_id"),),
        candidates=(("Notes", "Employee", "People", "employee_id", 4, 0.95, 0.5),),
    )

    detect_relationships(session, job.workspace_id, job.job_id)

    assert _definitions(session, job.job_id) == []
    assert _count(session, ImportRelationshipDetection) == 1


def test_unconfirmed_job_is_not_detected(session: Session):
    job = _job(
        session,
        sheets=(("Requests", "hr_request"),),
        maps=(("Requests", "Employee", "hr_request", "employee_id"),),
        status=ImportJobStatus.NEEDS_REVIEW,
        mapping_revision=0,
    )

    with pytest.raises(RelationshipDetectionError) as caught:
        detect_relationships(session, job.workspace_id, job.job_id)

    assert caught.value.code == "mapping_not_confirmed"
    assert _count(session, ImportRelationshipDetection) == 0
    assert _count(session, ImportRelationshipDefinition) == 0


def test_another_workspace_is_not_found(session: Session):
    job = _job(
        session,
        sheets=(("Requests", "hr_request"),),
        maps=(("Requests", "Employee", "hr_request", "employee_id"),),
    )

    with pytest.raises(RelationshipDetectionError) as caught:
        detect_relationships(session, uuid4(), job.job_id)

    assert caught.value.code == "import_not_found"
    assert caught.value.status_code == 404
    assert _count(session, ImportRelationshipDetection) == 0


def test_repeat_detect_keeps_an_invalid_definition_invalid(session: Session):
    job = _job(
        session,
        sheets=(("Requests", "hr_request"),),
        maps=(("Requests", "Employee", "hr_request", "employee_id"),),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    edge = _by_fk(_definitions(session, job.job_id), "hr_request", "employee_id")
    invalid = {
        "valid": False,
        "issues": [{"code": "review_note", "severity": "error", "message": "still invalid"}],
    }
    edge.validation = invalid
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    stored = _by_fk(_definitions(session, job.job_id), "hr_request", "employee_id")

    assert stored.validation == invalid
    assert _value(stored.status) == "trusted"
    assert _value(stored.confirmed_by) == "system"
    assert stored.user_modified is False


def test_unique_overlap_is_kept_on_trusted_registry_evidence(session: Session):
    job = _job(
        session,
        sheets=(("Requests", "hr_request"), ("People", "employee")),
        maps=(
            ("Requests", "Employee", "hr_request", "employee_id"),
            ("People", "Employee Id", "employee", "employee_id"),
        ),
        candidates=(("Requests", "Employee", "People", "employee_id", 5, 0.9, 0.8),),
    )

    detect_relationships(session, job.workspace_id, job.job_id)
    edge = _by_fk(_definitions(session, job.job_id), "hr_request", "employee_id")

    assert _value(edge.status) == "trusted"
    assert _value(edge.origin) == "registry"
    assert _value(edge.confirmed_by) == "system"
    assert edge.evidence["registry_match"] is True
    assert edge.evidence["foreign_key"] == "fk_hr_requests_employee_workspace_employees"
    assert edge.evidence["profile"]["left_column"] == "Employee"
    assert edge.evidence["profile"]["right_column"] == "employee_id"
    assert edge.evidence["profile"]["kind"] == "identifier_reference"
    assert any(reason.startswith("Registry relationship hr_request.employee_id") for reason in edge.evidence["reasons"])
    assert any(reason.startswith("value overlap with employee_id") for reason in edge.evidence["reasons"])


def test_profile_suggestion_is_not_promoted_when_the_field_is_mapped(session: Session):
    job = _job(
        session,
        sheets=(("Tickets", "vendor_ticket"), ("People", "employee")),
        maps=(
            ("Tickets", "Ticket Id", "vendor_ticket", "vendor_ticket_id"),
            ("People", "Employee Id", "employee", "employee_id"),
        ),
        candidates=(("Tickets", "Assignee", "People", "employee_id", 4, 0.91, 0.5),),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    edge = _by_fk(_definitions(session, job.job_id), "vendor_ticket", "assignee_employee_id")
    edge_id = edge.id
    assert _value(edge.status) == "suggested"
    assert _value(edge.origin) == "profile"
    _map_field(
        session,
        job.profile_id,
        "Tickets",
        "Assignee",
        "vendor_ticket",
        "assignee_employee_id",
    )
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    stored = _by_fk(_definitions(session, job.job_id), "vendor_ticket", "assignee_employee_id")

    assert stored.id == edge_id
    assert _value(stored.status) == "suggested"
    assert _value(stored.origin) == "profile"
    assert stored.confirmed_by is None
    assert stored.user_modified is False
    assert _value(stored.cardinality) == "many_to_one"
    assert stored.evidence["registry_match"] is True
    assert stored.evidence["profile"]["left_column"] == "Assignee"


def test_restored_junction_field_clears_only_the_missing_issue(session: Session):
    job = _job(
        session,
        sheets=(("Approvals", "approval"),),
        maps=(
            ("Approvals", "Claim", "approval", "expense_claim_id"),
            ("Approvals", "Approver", "approval", "approver_employee_id"),
        ),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    parent = _attach(
        session,
        job,
        _definitions(session, job.job_id),
        source_entity="expense_claim",
        source_field="expense_claim_id",
        target_entity="employee",
        target_field="employee_id",
    )
    _ignore(session, job.profile_id, "Approvals", "Claim")
    session.flush()
    detect_relationships(session, job.workspace_id, job.job_id)
    parent_row = next(row for row in _definitions(session, job.job_id) if row.id == parent.id)
    claim = _by_fk(_definitions(session, job.job_id), "approval", "expense_claim_id")
    note = {"code": "review_note", "severity": "warning", "message": "left by the user"}
    parent_row.validation = {
        "valid": False,
        "issues": [dict(item) for item in parent_row.validation["issues"]] + [note],
    }
    claim.validation = {
        "valid": False,
        "issues": [dict(item) for item in claim.validation["issues"]] + [note],
    }
    session.flush()
    _map_field(
        session,
        job.profile_id,
        "Approvals",
        "Claim",
        "approval",
        "expense_claim_id",
    )
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    parent_row = next(row for row in rows if row.id == parent.id)
    claim = _by_fk(rows, "approval", "expense_claim_id")
    approver = _by_fk(rows, "approval", "approver_employee_id")

    assert "junction_field_missing" not in _codes(claim)
    assert "junction_field_missing" not in _codes(parent_row)
    assert note in claim.validation["issues"]
    assert note in parent_row.validation["issues"]
    assert claim.validation["valid"] is False
    assert parent_row.validation["valid"] is False
    assert _value(claim.role) == "junction_fk"
    assert _value(claim.status) == "trusted"
    assert _value(claim.cardinality) == "many_to_one"
    assert claim.parent_definition_id == parent.id
    assert claim.fk_entity == "approval"
    assert _value(parent_row.status) == "suggested"
    assert _value(parent_row.cardinality) == "many_to_many"
    assert parent_row.source_entity == "expense_claim"
    assert parent_row.target_entity == "employee"
    assert parent_row.junction_entity == "approval"
    assert approver.parent_definition_id == parent.id
    assert _value(approver.status) == "trusted"


def test_restoring_one_junction_leg_leaves_the_other_missing(session: Session):
    job = _job(
        session,
        sheets=(("Approvals", "approval"),),
        maps=(
            ("Approvals", "Claim", "approval", "expense_claim_id"),
            ("Approvals", "Approver", "approval", "approver_employee_id"),
        ),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    parent = _attach(
        session,
        job,
        _definitions(session, job.job_id),
        source_entity="expense_claim",
        source_field="expense_claim_id",
        target_entity="employee",
        target_field="employee_id",
    )
    _ignore(session, job.profile_id, "Approvals", "Claim")
    _ignore(session, job.profile_id, "Approvals", "Approver")
    session.flush()
    detect_relationships(session, job.workspace_id, job.job_id)

    note = {"code": "review_note", "severity": "warning", "message": "left by the user"}
    rows = _definitions(session, job.job_id)
    parent_row = next(row for row in rows if row.id == parent.id)
    claim = _by_fk(rows, "approval", "expense_claim_id")
    approver = _by_fk(rows, "approval", "approver_employee_id")
    claim_missing = _missing_message(claim)
    approver_missing = _missing_message(approver)
    assert claim_missing in _messages(claim)
    assert approver_missing in _messages(approver)
    assert claim_missing in _messages(parent_row)
    assert approver_missing in _messages(parent_row)
    for row in (parent_row, claim, approver):
        row.validation = {
            "valid": False,
            "issues": [dict(item) for item in row.validation["issues"]] + [note],
        }
    session.flush()
    _map_field(
        session,
        job.profile_id,
        "Approvals",
        "Claim",
        "approval",
        "expense_claim_id",
    )
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    parent_row = next(row for row in rows if row.id == parent.id)
    claim = _by_fk(rows, "approval", "expense_claim_id")
    approver = _by_fk(rows, "approval", "approver_employee_id")

    assert claim_missing not in _messages(claim)
    assert "junction_field_missing" not in _codes(claim)
    assert note in claim.validation["issues"]
    assert claim.validation["valid"] is False
    assert approver_missing in _messages(approver)
    assert note in approver.validation["issues"]
    assert approver.validation["valid"] is False
    assert claim_missing not in _messages(parent_row)
    assert approver_missing in _messages(parent_row)
    assert note in parent_row.validation["issues"]
    assert parent_row.validation["valid"] is False
    _assert_junction_unchanged(parent_row, claim, approver, parent.id)

    _map_field(
        session,
        job.profile_id,
        "Approvals",
        "Approver",
        "approval",
        "approver_employee_id",
    )
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    parent_row = next(row for row in rows if row.id == parent.id)
    claim = _by_fk(rows, "approval", "expense_claim_id")
    approver = _by_fk(rows, "approval", "approver_employee_id")

    assert "junction_field_missing" not in _codes(claim)
    assert "junction_field_missing" not in _codes(approver)
    assert "junction_field_missing" not in _codes(parent_row)
    assert claim.validation["issues"] == [note]
    assert approver.validation["issues"] == [note]
    assert parent_row.validation["issues"] == [note]
    assert claim.validation["valid"] is False
    assert approver.validation["valid"] is False
    assert parent_row.validation["valid"] is False
    _assert_junction_unchanged(parent_row, claim, approver, parent.id)


def test_wrong_junction_owner_is_not_called_a_missing_field(session: Session):
    job = _job(
        session,
        sheets=(("Approvals", "approval"),),
        maps=(
            ("Approvals", "Claim", "approval", "expense_claim_id"),
            ("Approvals", "Approver", "approval", "approver_employee_id"),
        ),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    parent = _attach(
        session,
        job,
        _definitions(session, job.job_id),
        source_entity="expense_claim",
        source_field="expense_claim_id",
        target_entity="employee",
        target_field="employee_id",
    )
    parent.junction_entity = "expense_claim"
    session.flush()

    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    stored_parent = next(row for row in rows if row.id == parent.id)
    legs = [row for row in rows if row.id != parent.id]

    assert stored_parent.junction_entity == "expense_claim"
    assert stored_parent.source_entity == "expense_claim"
    assert stored_parent.target_entity == "employee"
    assert "junction_field_missing" not in _codes(stored_parent)
    assert len(legs) == 2
    for leg in legs:
        assert leg.fk_entity == "approval"
        assert leg.parent_definition_id == parent.id
        assert _value(leg.role) == "junction_fk"
        assert _value(leg.status) == "trusted"
        assert "junction_field_missing" not in _codes(leg)
        assert leg.evidence["registry_match"] is True


class _Job:
    def __init__(self, workspace_id: UUID, job_id: UUID, profile_id: UUID) -> None:
        self.workspace_id = workspace_id
        self.job_id = job_id
        self.profile_id = profile_id


def _job(
    session: Session,
    *,
    sheets: tuple[tuple[str, str | None], ...],
    maps: tuple[tuple[str, str, str, str], ...],
    candidates: tuple[tuple[str, str, str, str, int, float, float], ...] = (),
    profiles: tuple[tuple[str, str, float], ...] = (),
    status: ImportJobStatus = ImportJobStatus.CONFIRMED,
    mapping_revision: int = 1,
) -> _Job:
    workspace = Workspace(name="Acme", slug="acme-" + uuid4().hex[:12])
    session.add(workspace)
    session.flush()
    version = session.scalar(select(SchemaVersion).where(SchemaVersion.version == SCHEMA_VERSION))
    if version is None:
        version = SchemaVersion(version=SCHEMA_VERSION, document=registry_document(get_registry()))
        session.add(version)
        session.flush()
    profile = MappingProfile(
        workspace_id=workspace.id,
        name="profile-" + uuid4().hex[:8],
        version=1,
        status=MappingProfileStatus.ACTIVE,
        schema_version_id=version.id,
        structural_fingerprint=SHA,
        structure={},
    )
    session.add(profile)
    session.flush()
    for sheet_name, source, entity, field in maps:
        session.add(
            FieldMapping(
                profile_id=profile.id,
                sheet_name=sheet_name,
                source_field=source,
                canonical_entity=entity,
                canonical_field=field,
                disposition=FieldDisposition.MAP,
                rank_score=1,
                explanation=[],
                origin=MappingOrigin.HUMAN,
            )
        )
    job = ImportJob(
        workspace_id=workspace.id,
        status=status,
        filename="import.csv",
        sha256=SHA,
        mapping_profile_id=profile.id,
        mapping_revision=mapping_revision,
        allow_partial=False,
    )
    session.add(job)
    session.flush()
    dataset = UploadedDataset(
        job_id=job.id,
        storage_key=f"{workspace.id}/{job.id}/import.csv",
        media_type="text/csv",
        size=1,
        checksum=SHA,
    )
    session.add(dataset)
    session.flush()
    sheet_ids: dict[str, UUID] = {}
    for name, entity in sheets:
        sheet = DatasetSheet(
            dataset_id=dataset.id,
            name=name,
            row_count=4,
            column_count=2,
            header_row=0,
            classified_entity=entity,
            classification_rank=0.9 if entity else 0,
        )
        session.add(sheet)
        session.flush()
        sheet_ids[name] = sheet.id
    for sheet_name, source, ratio in profiles:
        session.add(
            ColumnProfile(
                sheet_id=sheet_ids[sheet_name],
                source_name=source,
                ordinal=0,
                inferred_type="string",
                null_count=0,
                null_ratio=0,
                distinct_count=4,
                distinct_ratio=ratio,
                date_formats={},
                currencies={},
                sample_values=["E1"],
                pattern_tags=["identifier"],
            )
        )
    for left_sheet, left_column, right_sheet, right_column, overlap, left_cov, right_cov in candidates:
        session.add(
            ColumnRelationshipCandidate(
                dataset_id=dataset.id,
                left_sheet_id=sheet_ids[left_sheet],
                right_sheet_id=sheet_ids[right_sheet],
                left_column=left_column,
                right_column=right_column,
                overlap_count=overlap,
                left_coverage=left_cov,
                right_coverage=right_cov,
                kind=CandidateKind.IDENTIFIER_REFERENCE,
            )
        )
    session.flush()
    return _Job(workspace.id, job.id, profile.id)


def _definitions(session: Session, job_id: UUID) -> list[ImportRelationshipDefinition]:
    return list(
        session.scalars(
            select(ImportRelationshipDefinition).where(ImportRelationshipDefinition.job_id == job_id)
        ).all()
    )


def _by_fk(
    rows: list[ImportRelationshipDefinition],
    entity: str,
    field: str,
) -> ImportRelationshipDefinition:
    matches = [row for row in rows if row.fk_entity == entity and row.fk_field == field]
    assert len(matches) == 1
    return matches[0]


def _reverse_to_one_to_many(row: ImportRelationshipDefinition) -> None:
    row.source_entity = "employee"
    row.source_field = "employee_id"
    row.target_entity = "hr_request"
    row.target_field = "employee_id"
    row.cardinality = RelationshipCardinality.ONE_TO_MANY
    row.fk_entity = "hr_request"
    row.fk_field = "employee_id"
    row.referenced_entity = "employee"
    row.referenced_field = "employee_id"
    row.status = RelationshipDefinitionStatus.SUGGESTED
    row.confirmed_by = None
    row.review_required = True
    row.user_modified = True


def _attach(
    session: Session,
    job: _Job,
    legs: list[ImportRelationshipDefinition],
    *,
    source_entity: str,
    source_field: str,
    target_entity: str,
    target_field: str,
) -> ImportRelationshipDefinition:
    parent = ImportRelationshipDefinition(
        job_id=job.job_id,
        workspace_id=job.workspace_id,
        mapping_revision=1,
        role=RelationshipDefinitionRole.MANY_TO_MANY,
        source_entity=source_entity,
        source_field=source_field,
        target_entity=target_entity,
        target_field=target_field,
        cardinality=RelationshipCardinality.MANY_TO_MANY,
        fk_entity=None,
        fk_field=None,
        referenced_entity=None,
        referenced_field=None,
        dangling=RelationshipDangling.ERROR,
        status=RelationshipDefinitionStatus.SUGGESTED,
        origin=RelationshipDefinitionOrigin.USER,
        review_required=True,
        user_modified=True,
        confirmed_by=None,
        junction_entity="approval",
        parent_definition_id=None,
        prior_direct=None,
        evidence={"registry_match": False, "foreign_key": None, "unique_constraint": None, "profile": None, "reasons": []},
        validation={"valid": True, "issues": []},
    )
    session.add(parent)
    session.flush()
    for leg in legs:
        leg.role = RelationshipDefinitionRole.JUNCTION_FK
        leg.parent_definition_id = parent.id
        leg.junction_entity = None
        leg.prior_direct = {
            "status": "trusted",
            "confirmed_by": "system",
            "user_modified": False,
            "review_required": False,
        }
    session.flush()
    return parent


def _user_direct(
    session: Session,
    job: _Job,
    *,
    fk_entity: str,
    fk_field: str,
    referenced_entity: str,
    referenced_field: str,
    dangling: RelationshipDangling,
) -> ImportRelationshipDefinition:
    row = ImportRelationshipDefinition(
        job_id=job.job_id,
        workspace_id=job.workspace_id,
        mapping_revision=1,
        role=RelationshipDefinitionRole.DIRECT,
        source_entity=fk_entity,
        source_field=fk_field,
        target_entity=referenced_entity,
        target_field=referenced_field,
        cardinality=RelationshipCardinality.MANY_TO_ONE,
        fk_entity=fk_entity,
        fk_field=fk_field,
        referenced_entity=referenced_entity,
        referenced_field=referenced_field,
        dangling=dangling,
        status=RelationshipDefinitionStatus.SUGGESTED,
        origin=RelationshipDefinitionOrigin.USER,
        review_required=True,
        user_modified=True,
        confirmed_by=None,
        junction_entity=None,
        parent_definition_id=None,
        prior_direct=None,
        evidence={"kept": True},
        validation={"valid": True, "issues": [{"code": "kept", "severity": "warning", "message": "keep"}]},
    )
    session.add(row)
    session.flush()
    return row


def _map_field(
    session: Session,
    profile_id: UUID,
    sheet_name: str,
    source_field: str,
    entity: str,
    field: str,
) -> None:
    mapping = session.scalar(
        select(FieldMapping).where(
            FieldMapping.profile_id == profile_id,
            FieldMapping.sheet_name == sheet_name,
            FieldMapping.source_field == source_field,
        )
    )
    if mapping is None:
        session.add(
            FieldMapping(
                profile_id=profile_id,
                sheet_name=sheet_name,
                source_field=source_field,
                canonical_entity=entity,
                canonical_field=field,
                disposition=FieldDisposition.MAP,
                rank_score=1,
                explanation=[],
                origin=MappingOrigin.HUMAN,
            )
        )
        return
    mapping.disposition = FieldDisposition.MAP
    mapping.canonical_entity = entity
    mapping.canonical_field = field


def _ignore(session: Session, profile_id: UUID, sheet_name: str, source_field: str) -> None:
    mapping = session.scalar(
        select(FieldMapping).where(
            FieldMapping.profile_id == profile_id,
            FieldMapping.sheet_name == sheet_name,
            FieldMapping.source_field == source_field,
        )
    )
    assert mapping is not None
    mapping.disposition = FieldDisposition.IGNORE
    mapping.canonical_entity = None
    mapping.canonical_field = None


def test_recompute_accepts_trusted_suggested_and_approved_relationships(session: Session):
    job = _detected_people_and_requests(session)
    recompute_relationship_validation(session, _import_job(session, job))
    trusted = _by_fk(_definitions(session, job.job_id), "hr_request", "employee_id")
    assert trusted.validation == {"valid": True, "issues": []}
    assert _value(trusted.status) == "trusted"
    assert _value(trusted.origin) == "registry"
    _add_meeting(session, job)

    created = create_relationship_definition(
        session,
        job.workspace_id,
        job.job_id,
        _direct("meeting", "client_id", "client", "client_id", "many_to_one"),
    )
    assert _value(created.row.status) == "suggested"
    assert _value(created.row.origin) == "user"
    assert created.row.user_modified is True
    assert created.row.confirmed_by is None
    assert created.row.validation == {"valid": True, "issues": []}

    approved = update_relationship_definition(
        session,
        job.workspace_id,
        job.job_id,
        trusted.id,
        DefinitionWrite(status="approved", present=frozenset({"status"})),
    )
    assert _value(approved.row.status) == "approved"
    assert _value(approved.row.confirmed_by) == "user"
    assert approved.row.user_modified is False
    assert approved.row.validation == {"valid": True, "issues": []}


def test_structural_create_failures_write_nothing(session: Session):
    job = _detected_people_and_requests(session)
    before = _count(session, ImportRelationshipDefinition)
    cases = (
        (_direct("nope", "employee_id", "employee", "employee_id", "many_to_one"), "invalid_relationship"),
        (_direct("hr_request", "employee_id", "employee", "employee_id", "one_to_many"), "cardinality_direction_mismatch"),
        (_direct("hr_request", "employee_id", "employee", "full_name", "many_to_one"), "target_field_not_reference_key"),
        (_direct("hr_request", "request_type", "employee", "employee_id", "many_to_one"), "foreign_key_field_unavailable"),
        (_direct("employee", "manager_id", "employee", "employee_id", "one_to_one"), "cardinality_uniqueness_missing"),
        (_direct("expense_claim", "expense_claim_id", "employee", "employee_id", "many_to_many"), "junction_entity_missing"),
        (
            _direct(
                "expense_claim",
                "expense_claim_id",
                "employee",
                "employee_id",
                "many_to_many",
                junction_entity="client",
            ),
            "junction_unassigned",
        ),
        (
            _direct(
                "vendor",
                "vendor_id",
                "employee",
                "employee_id",
                "many_to_many",
                junction_entity="approval",
            ),
            "junction_field_missing",
        ),
        (
            _direct(
                "expense_claim",
                "expense_claim_id",
                "vendor",
                "vendor_id",
                "many_to_many",
                junction_entity="approval",
            ),
            "junction_field_missing",
        ),
    )
    for write, code in cases:
        with pytest.raises(RelationshipDefinitionError) as caught:
            create_relationship_definition(session, job.workspace_id, job.job_id, write)
        assert caught.value.code == code
        assert caught.value.status_code == 400
    assert _count(session, ImportRelationshipDefinition) == before


def test_suggested_or_rejected_leg_is_not_adopted(session: Session):
    job = _job(
        session,
        sheets=(("Approvals", "approval"),),
        maps=(
            ("Approvals", "Approval Id", "approval", "approval_id"),
            ("Approvals", "Claim", "approval", "expense_claim_id"),
            ("Approvals", "Approver", "approval", "approver_employee_id"),
        ),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    rows = _definitions(session, job.job_id)
    assert {_value(row.role) for row in rows} == {"direct"}
    claim = _by_fk(rows, "approval", "expense_claim_id")
    claim.status = RelationshipDefinitionStatus.SUGGESTED
    claim.confirmed_by = None
    claim.review_required = True
    claim.user_modified = True
    session.flush()
    before = _count(session, ImportRelationshipDefinition)

    with pytest.raises(RelationshipDefinitionError) as caught:
        create_relationship_definition(
            session,
            job.workspace_id,
            job.job_id,
            _direct(
                "expense_claim",
                "expense_claim_id",
                "employee",
                "employee_id",
                "many_to_many",
                junction_entity="approval",
            ),
        )

    assert caught.value.code == "relationships_need_review"
    assert caught.value.status_code == 409
    assert _count(session, ImportRelationshipDefinition) == before
    assert _value(claim.role) == "direct"

    claim.status = RelationshipDefinitionStatus.REJECTED
    claim.confirmed_by = RelationshipConfirmation.USER
    claim.review_required = False
    session.flush()
    with pytest.raises(RelationshipDefinitionError) as rejected:
        create_relationship_definition(
            session,
            job.workspace_id,
            job.job_id,
            _direct(
                "expense_claim",
                "expense_claim_id",
                "employee",
                "employee_id",
                "many_to_many",
                junction_entity="approval",
            ),
        )
    assert rejected.value.code == "relationship_rejected"
    assert _count(session, ImportRelationshipDefinition) == before


def test_rejection_validation_follows_whether_the_foreign_key_is_required(session: Session):
    job = _detected_people_and_requests(session)
    required = _by_fk(_definitions(session, job.job_id), "hr_request", "employee_id")
    optional = _by_fk(_definitions(session, job.job_id), "employee", "manager_id")

    delete_relationship_definition(session, job.workspace_id, job.job_id, required.id)
    delete_relationship_definition(session, job.workspace_id, job.job_id, optional.id)
    session.expire_all()
    required = _by_fk(_definitions(session, job.job_id), "hr_request", "employee_id")
    optional = _by_fk(_definitions(session, job.job_id), "employee", "manager_id")

    assert _value(required.status) == "rejected"
    assert required.validation["valid"] is False
    assert _codes(required) == ["required_relationship_rejected"]
    assert _value(optional.status) == "rejected"
    assert optional.validation == {"valid": True, "issues": []}


def test_many_to_many_recompute_checks_both_legs_and_ownership(session: Session):
    job = _job(
        session,
        sheets=(("Approvals", "approval"), ("People", "employee"), ("Claims", "expense_claim")),
        maps=(
            ("Approvals", "Approval Id", "approval", "approval_id"),
            ("Approvals", "Claim", "approval", "expense_claim_id"),
            ("Approvals", "Approver", "approval", "approver_employee_id"),
            ("People", "Employee Id", "employee", "employee_id"),
            ("Claims", "Claim", "expense_claim", "expense_claim_id"),
        ),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    created = create_relationship_definition(
        session,
        job.workspace_id,
        job.job_id,
        _direct(
            "expense_claim",
            "expense_claim_id",
            "employee",
            "employee_id",
            "many_to_many",
            junction_entity="approval",
        ),
    )
    assert created.row.validation == {"valid": True, "issues": []}
    assert len(created.leg_definition_ids) == 2
    parent = created.row
    claim = _by_fk(_definitions(session, job.job_id), "approval", "expense_claim_id")
    assert _value(claim.role) == "junction_fk"
    assert claim.validation == {"valid": True, "issues": []}

    parent.junction_entity = "expense_claim"
    session.flush()
    recompute_relationship_validation(session, _import_job(session, job))
    assert parent.validation["valid"] is False
    assert "invalid_relationship" in _codes(parent)
    assert "invalid_relationship" in _codes(claim)
    assert _value(claim.role) == "junction_fk"
    assert claim.parent_definition_id == parent.id
    assert claim.fk_entity == "approval"


def test_one_to_one_validation_uses_only_explicit_uniqueness(session: Session, monkeypatch):
    job = _detected_people_and_requests(session)
    manager = _by_fk(_definitions(session, job.job_id), "employee", "manager_id")
    manager.cardinality = RelationshipCardinality.ONE_TO_ONE
    session.flush()

    recompute_relationship_validation(session, _import_job(session, job))
    assert "cardinality_uniqueness_missing" in _codes(manager)
    assert _value(manager.cardinality) == "one_to_one"

    monkeypatch.setattr(
        "relay.ingestion.relationship_definitions._field_is_unique",
        lambda _registry, _entity, _field: True,
    )
    recompute_relationship_validation(session, _import_job(session, job))
    assert manager.validation == {"valid": True, "issues": []}
    assert _value(manager.cardinality) == "one_to_one"
    assert manager.fk_field == "manager_id"


def test_recompute_clears_only_issues_that_no_longer_apply(session: Session):
    job = _detected_people_and_requests(session)
    manager = _by_fk(_definitions(session, job.job_id), "employee", "manager_id")
    evidence = dict(manager.evidence)
    origin = _value(manager.origin)
    status = _value(manager.status)
    manager.cardinality = RelationshipCardinality.ONE_TO_ONE
    _ignore(session, job.profile_id, "People", "Manager Id")
    session.flush()

    recompute_relationship_validation(session, _import_job(session, job))
    assert set(_codes(manager)) == {"cardinality_uniqueness_missing", "foreign_key_field_unavailable"}

    _map_field(session, job.profile_id, "People", "Manager Id", "employee", "manager_id")
    session.flush()
    recompute_relationship_validation(session, _import_job(session, job))
    assert _codes(manager) == ["cardinality_uniqueness_missing"]

    manager.cardinality = RelationshipCardinality.MANY_TO_ONE
    session.flush()
    recompute_relationship_validation(session, _import_job(session, job))
    second = dict(manager.validation)
    recompute_relationship_validation(session, _import_job(session, job))

    assert manager.validation == {"valid": True, "issues": []}
    assert manager.validation == second
    assert manager.evidence == evidence
    assert _value(manager.origin) == origin
    assert _value(manager.status) == status
    assert manager.source_entity == "employee"
    assert manager.source_field == "manager_id"
    assert manager.target_entity == "employee"
    assert manager.target_field == "employee_id"
    assert manager.parent_definition_id is None


def test_unmapped_direct_cannot_be_approved(session: Session):
    job = _detected_people_and_requests(session)
    created = create_relationship_definition(
        session,
        job.workspace_id,
        job.job_id,
        _direct("invoice", "client_id", "client", "client_id", "many_to_one"),
    )
    assert created.row.validation["valid"] is False
    assert _codes(created.row) == ["foreign_key_field_unavailable"]
    before = (
        _value(created.row.status),
        _value(created.row.origin),
        _value(created.row.cardinality),
        created.row.source_entity,
        created.row.target_entity,
    )

    with pytest.raises(RelationshipDefinitionError) as caught:
        update_relationship_definition(
            session,
            job.workspace_id,
            job.job_id,
            created.row.id,
            DefinitionWrite(status="approved", present=frozenset({"status"})),
        )
    assert caught.value.code == "relationship_invalid"
    stored = session.get(ImportRelationshipDefinition, created.row.id)
    assert stored is not None
    assert _value(stored.status) == before[0] == "suggested"
    assert _value(stored.origin) == before[1]
    assert _value(stored.cardinality) == before[2]
    assert stored.source_entity == before[3]
    assert stored.target_entity == before[4]


def _detected_people_and_requests(session: Session) -> _Job:
    job = _job(
        session,
        sheets=(
            ("People", "employee"),
            ("Requests", "hr_request"),
            ("Approvals", "approval"),
            ("Expenses", "expense_claim"),
        ),
        maps=(
            ("People", "Employee Id", "employee", "employee_id"),
            ("People", "Manager Id", "employee", "manager_id"),
            ("Requests", "Request", "hr_request", "hr_request_id"),
            ("Requests", "Employee", "hr_request", "employee_id"),
            ("Approvals", "Approval Id", "approval", "approval_id"),
            ("Approvals", "Claim", "approval", "expense_claim_id"),
            ("Approvals", "Approver", "approval", "approver_employee_id"),
            ("Expenses", "Claim", "expense_claim", "expense_claim_id"),
            ("Expenses", "Employee", "expense_claim", "employee_id"),
        ),
    )
    detect_relationships(session, job.workspace_id, job.job_id)
    return job


def _add_meeting(session: Session, job: _Job) -> None:
    dataset = session.scalar(select(UploadedDataset).where(UploadedDataset.job_id == job.job_id))
    assert dataset is not None
    session.add(
        DatasetSheet(
            dataset_id=dataset.id,
            name="Meetings",
            row_count=1,
            column_count=2,
            header_row=0,
            classified_entity="meeting",
            classification_rank=0.9,
        )
    )
    session.add(
        FieldMapping(
            profile_id=job.profile_id,
            sheet_name="Meetings",
            source_field="Client",
            canonical_entity="meeting",
            canonical_field="client_id",
            disposition=FieldDisposition.MAP,
            rank_score=1,
            explanation=[],
            origin=MappingOrigin.HUMAN,
        )
    )
    session.flush()


def _import_job(session: Session, job: _Job) -> ImportJob:
    stored = session.get(ImportJob, job.job_id)
    assert stored is not None
    return stored


def _direct(
    source_entity: str,
    source_field: str,
    target_entity: str,
    target_field: str,
    cardinality: str,
    junction_entity: str | None = None,
) -> DefinitionWrite:
    return DefinitionWrite(
        source_entity=source_entity,
        source_field=source_field,
        target_entity=target_entity,
        target_field=target_field,
        cardinality=cardinality,
        junction_entity=junction_entity,
        present=frozenset(
            {
                "source_entity",
                "source_field",
                "target_entity",
                "target_field",
                "cardinality",
                "junction_entity",
            }
        ),
    )


def _codes(row: ImportRelationshipDefinition) -> list[str]:
    return [item["code"] for item in row.validation["issues"]]


def _messages(row: ImportRelationshipDefinition) -> list[str]:
    return [item["message"] for item in row.validation["issues"]]


def _missing_message(leg: ImportRelationshipDefinition) -> str:
    return (
        f"Mapped field {leg.fk_entity}.{leg.fk_field} is gone, "
        "so this junction leg is no longer available."
    )


def _assert_junction_unchanged(
    parent: ImportRelationshipDefinition,
    claim: ImportRelationshipDefinition,
    approver: ImportRelationshipDefinition,
    parent_id: UUID,
) -> None:
    assert _value(parent.status) == "suggested"
    assert _value(parent.cardinality) == "many_to_many"
    assert parent.source_entity == "expense_claim"
    assert parent.source_field == "expense_claim_id"
    assert parent.target_entity == "employee"
    assert parent.target_field == "employee_id"
    assert parent.junction_entity == "approval"
    assert parent.confirmed_by is None
    for leg in (claim, approver):
        assert _value(leg.role) == "junction_fk"
        assert _value(leg.status) == "trusted"
        assert _value(leg.cardinality) == "many_to_one"
        assert _value(leg.confirmed_by) == "system"
        assert leg.user_modified is False
        assert leg.parent_definition_id == parent_id
        assert leg.fk_entity == "approval"
        assert leg.source_entity == "approval"


def _count(session: Session, model) -> int:
    return int(session.scalar(select(func.count()).select_from(model)) or 0)


def _value(item: object) -> str:
    return item.value if hasattr(item, "value") else str(item)
