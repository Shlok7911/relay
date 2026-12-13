"""Relationship definition HTTP API. Jobs that never detect keep the old resolver."""

from io import BytesIO
from uuid import UUID

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from relay.ingestion import confirmation
from relay.ingestion.confirmation import MappingDecision, confirm_mappings
from relay.models import (
    ImportJob,
    ImportPreview,
    ImportRelationshipDefinition,
    ImportRelationshipDetection,
    RelationshipLink,
    RelationshipResolution,
)
from relay.models.enums import ImportJobStatus, RelationshipDefinitionRole
from relay.registry.catalog import get_registry

HR = {
    "source_entity": "hr_request",
    "source_field": "employee_id",
    "target_entity": "employee",
    "target_field": "employee_id",
    "cardinality": "many_to_one",
}

INVOICE = {
    "source_entity": "invoice",
    "source_field": "client_id",
    "target_entity": "client",
    "target_field": "client_id",
    "cardinality": "many_to_one",
}


def test_get_before_detection_inserts_nothing(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    before_definitions = _count(session, ImportRelationshipDefinition)
    before_detections = _count(session, ImportRelationshipDetection)

    listed = client.get(_definitions(job_id), headers=_headers(owner))

    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["detected"] is False
    assert body["definitions"] == []
    assert body["job_id"] == job_id
    assert body["mapping_revision"] == 1
    assert body["schema_version"] == "1.0.0"
    assert body["entity_order"] == list(get_registry().keys())
    assert "prior_direct" not in listed.text
    assert _count(session, ImportRelationshipDefinition) == before_definitions
    assert _count(session, ImportRelationshipDetection) == before_detections


def test_detect_then_get_round_trips_the_trusted_hr_relationship(client, session, temp_dir):
    owner, job_id = _confirmed(client)

    detected = client.post(_definitions(job_id) + "/detect", headers=_headers(owner), json={})
    listed = client.get(_definitions(job_id), headers=_headers(owner))

    assert detected.status_code == 200, detected.text
    assert listed.status_code == 200, listed.text
    assert detected.json()["detected"] is True
    assert listed.json() == detected.json()
    edge = _fk(listed.json(), "hr_request", "employee_id")
    assert edge["role"] == "direct"
    assert edge["cardinality"] == "many_to_one"
    assert edge["target_entity"] == "employee"
    assert edge["target_field"] == "employee_id"
    assert edge["status"] == "trusted"
    assert edge["origin"] == "registry"
    assert edge["confirmed_by"] == "system"
    assert edge["user_modified"] is False
    assert edge["review_required"] is False
    assert edge["leg_definition_ids"] == []
    assert edge["evidence"]["registry_match"] is True
    assert "prior_direct" not in edge

    again = client.post(_definitions(job_id), headers=_headers(owner), json=HR)
    assert again.status_code == 200, again.text
    assert again.json()["id"] == edge["id"]
    assert again.json()["status"] == "trusted"
    session.expire_all()
    assert _fk_count(session, job_id, "hr_request", "employee_id") == 1


def test_other_workspace_cannot_read_or_create(client, temp_dir):
    owner, job_id = _confirmed(client)
    other = _workspace(client, "Other")

    denied_get = client.get(_definitions(job_id), headers=_headers(other))
    denied_detect = client.post(_definitions(job_id) + "/detect", headers=_headers(other), json={})
    denied_create = client.post(_definitions(job_id), headers=_headers(other), json=INVOICE)

    assert denied_get.status_code == 404
    assert denied_detect.status_code == 404
    assert denied_create.status_code == 404
    assert denied_get.json()["detail"]["code"] == "import_not_found"
    assert denied_detect.json()["detail"]["code"] == "import_not_found"
    assert denied_create.json()["detail"]["code"] == "import_not_found"


def test_cardinality_direction_mismatch_is_rejected(client, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    edge = _fk(_list(client, owner, job_id), "hr_request", "employee_id")

    response = client.patch(
        _definitions(job_id, edge["id"]),
        headers=_headers(owner),
        json={**HR, "cardinality": "one_to_many"},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "cardinality_direction_mismatch"
    assert _fk(_list(client, owner, job_id), "hr_request", "employee_id")["cardinality"] == "many_to_one"


def test_one_to_one_without_uniqueness_is_rejected(client, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    edge = _fk(_list(client, owner, job_id), "employee", "manager_id")

    response = client.patch(
        _definitions(job_id, edge["id"]),
        headers=_headers(owner),
        json={"cardinality": "one_to_one"},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "cardinality_uniqueness_missing"
    assert _fk(_list(client, owner, job_id), "employee", "manager_id")["status"] == "trusted"


def test_new_direct_is_suggested_and_repeat_keeps_it(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)

    created = client.post(_definitions(job_id), headers=_headers(owner), json=INVOICE)
    repeated = client.post(_definitions(job_id), headers=_headers(owner), json=INVOICE)

    assert created.status_code == 200, created.text
    body = created.json()
    assert body["status"] == "suggested"
    assert body["origin"] == "user"
    assert body["user_modified"] is True
    assert body["confirmed_by"] is None
    assert body["review_required"] is True
    assert body["role"] == "direct"
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == body["id"]
    assert repeated.json()["status"] == "suggested"
    session.expire_all()
    assert _fk_count(session, job_id, "invoice", "client_id") == 1


def test_reversing_a_direct_updates_the_same_row(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    created = client.post(_definitions(job_id), headers=_headers(owner), json=INVOICE)
    assert created.status_code == 200, created.text

    reversed_edge = client.post(
        _definitions(job_id),
        headers=_headers(owner),
        json={
            "source_entity": "client",
            "source_field": "client_id",
            "target_entity": "invoice",
            "target_field": "client_id",
            "cardinality": "one_to_many",
        },
    )

    assert reversed_edge.status_code == 200, reversed_edge.text
    body = reversed_edge.json()
    assert body["id"] == created.json()["id"]
    assert body["status"] == "suggested"
    assert body["cardinality"] == "one_to_many"
    assert body["source_entity"] == "client"
    assert body["fk_entity"] == "invoice"
    assert body["fk_field"] == "client_id"
    assert body["origin"] == "user"
    session.expire_all()
    assert _fk_count(session, job_id, "invoice", "client_id") == 1


def test_many_to_many_adopts_existing_directs_and_reverse_keeps_them(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    before = _list(client, owner, job_id)
    claim = _fk(before, "approval", "expense_claim_id")
    approver = _fk(before, "approval", "approver_employee_id")

    created = client.post(_definitions(job_id), headers=_headers(owner), json=_many("expense_claim", "employee"))
    listed = _list(client, owner, job_id)

    assert created.status_code == 200, created.text
    parent = created.json()
    assert parent["role"] == "many_to_many"
    assert parent["status"] == "suggested"
    assert parent["origin"] == "user"
    assert parent["confirmed_by"] is None
    assert set(parent["leg_definition_ids"]) == {claim["id"], approver["id"]}
    assert "prior_direct" not in created.text
    adopted_claim = _fk(listed, "approval", "expense_claim_id")
    adopted_approver = _fk(listed, "approval", "approver_employee_id")
    assert adopted_claim["role"] == "junction_fk"
    assert adopted_approver["role"] == "junction_fk"
    assert adopted_claim["evidence"] == claim["evidence"]
    assert adopted_approver["evidence"] == approver["evidence"]
    assert adopted_claim["id"] == claim["id"]
    assert adopted_approver["id"] == approver["id"]
    session.expire_all()
    assert _fk_count(session, job_id, "approval", "expense_claim_id") == 1
    assert _fk_count(session, job_id, "approval", "approver_employee_id") == 1
    stored_before = _count(session, ImportRelationshipDefinition, job_id)

    reversed_parent = client.post(
        _definitions(job_id),
        headers=_headers(owner),
        json=_many("employee", "expense_claim"),
    )

    assert reversed_parent.status_code == 200, reversed_parent.text
    assert reversed_parent.json()["id"] == parent["id"]
    assert reversed_parent.json()["source_entity"] == "employee"
    assert reversed_parent.json()["target_entity"] == "expense_claim"
    assert set(reversed_parent.json()["leg_definition_ids"]) == {claim["id"], approver["id"]}
    session.expire_all()
    assert _count(session, ImportRelationshipDefinition, job_id) == stored_before
    assert _parent_count(session, job_id) == 1


def test_opposite_many_to_many_creation_order_yields_one_parent(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    before = _list(client, owner, job_id)
    legs = {
        _fk(before, "approval", "expense_claim_id")["id"],
        _fk(before, "approval", "approver_employee_id")["id"],
    }

    first = client.post(_definitions(job_id), headers=_headers(owner), json=_many("employee", "expense_claim"))
    second = client.post(_definitions(job_id), headers=_headers(owner), json=_many("expense_claim", "employee"))

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["status"] == "suggested"
    assert second.json()["id"] == first.json()["id"]
    assert set(first.json()["leg_definition_ids"]) == legs
    assert set(second.json()["leg_definition_ids"]) == legs
    session.expire_all()
    assert _parent_count(session, job_id) == 1


def test_direct_create_against_an_attached_leg_is_owned(client, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    parent = client.post(_definitions(job_id), headers=_headers(owner), json=_many("expense_claim", "employee"))
    assert parent.status_code == 200, parent.text

    owned = client.post(
        _definitions(job_id),
        headers=_headers(owner),
        json={
            "source_entity": "approval",
            "source_field": "expense_claim_id",
            "target_entity": "expense_claim",
            "target_field": "expense_claim_id",
            "cardinality": "many_to_one",
        },
    )

    assert owned.status_code == 409, owned.text
    assert owned.json()["detail"]["code"] == "relationship_already_owned"
    assert parent.json()["id"] in owned.json()["detail"]["message"]


def test_patch_without_status_demotes_a_trusted_relationship(client, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    edge = _fk(_list(client, owner, job_id), "hr_request", "employee_id")

    saved = client.patch(
        _definitions(job_id, edge["id"]),
        headers=_headers(owner),
        json={
            "source_entity": "employee",
            "source_field": "employee_id",
            "target_entity": "hr_request",
            "target_field": "employee_id",
            "cardinality": "one_to_many",
        },
    )

    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["id"] == edge["id"]
    assert body["status"] == "suggested"
    assert body["status"] != "approved"
    assert body["origin"] == "registry"
    assert body["user_modified"] is True
    assert body["confirmed_by"] is None


def test_explicit_approval_sets_confirmed_by_user(client, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    edge = _fk(_list(client, owner, job_id), "employee", "manager_id")

    approved = client.patch(
        _definitions(job_id, edge["id"]),
        headers=_headers(owner),
        json={"status": "approved"},
    )

    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "approved"
    assert body["confirmed_by"] == "user"
    assert body["user_modified"] is False
    assert body["origin"] == "registry"


def test_deleting_a_registry_relationship_rejects_it_and_detect_keeps_the_rejection(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    edge = _fk(_list(client, owner, job_id), "hr_request", "employee_id")

    removed = client.delete(_definitions(job_id, edge["id"]), headers=_headers(owner))
    _detect(client, owner, job_id)
    listed = _list(client, owner, job_id)

    assert removed.status_code == 200, removed.text
    assert removed.json()["status"] == "rejected"
    assert removed.json()["confirmed_by"] == "user"
    assert removed.json()["user_modified"] is True
    assert removed.json()["id"] == edge["id"]
    again = _fk(listed, "hr_request", "employee_id")
    assert again["id"] == edge["id"]
    assert again["status"] == "rejected"
    session.expire_all()
    assert _fk_count(session, job_id, "hr_request", "employee_id") == 1


def test_deleting_a_many_to_many_parent_restores_its_legs(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    before = _list(client, owner, job_id)
    claim = _fk(before, "approval", "expense_claim_id")
    approver = _fk(before, "approval", "approver_employee_id")
    parent = client.post(_definitions(job_id), headers=_headers(owner), json=_many("expense_claim", "employee"))
    assert parent.status_code == 200, parent.text

    removed = client.delete(_definitions(job_id, parent.json()["id"]), headers=_headers(owner))
    listed = _list(client, owner, job_id)

    assert removed.status_code == 204, removed.text
    assert removed.content == b""
    restored_claim = _fk(listed, "approval", "expense_claim_id")
    restored_approver = _fk(listed, "approval", "approver_employee_id")
    assert restored_claim["role"] == "direct"
    assert restored_approver["role"] == "direct"
    assert restored_claim["status"] == claim["status"] == "trusted"
    assert restored_approver["status"] == approver["status"] == "trusted"
    assert restored_claim["evidence"] == claim["evidence"]
    assert restored_approver["evidence"] == approver["evidence"]
    assert restored_claim["confirmed_by"] == "system"
    assert restored_approver["user_modified"] is False
    assert all(item["role"] != "many_to_many" for item in listed["definitions"])
    session.expire_all()
    assert _parent_count(session, job_id) == 0


def test_locked_jobs_reject_definition_writes(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    edge = _fk(_list(client, owner, job_id), "hr_request", "employee_id")
    job = session.get(ImportJob, UUID(job_id))
    assert job is not None

    for status in (ImportJobStatus.COMMITTING, ImportJobStatus.COMMITTED):
        job.status = status
        session.commit()
        detect = client.post(_definitions(job_id) + "/detect", headers=_headers(owner), json={})
        create = client.post(_definitions(job_id), headers=_headers(owner), json=INVOICE)
        patch = client.patch(
            _definitions(job_id, edge["id"]),
            headers=_headers(owner),
            json={"status": "approved"},
        )
        delete = client.delete(_definitions(job_id, edge["id"]), headers=_headers(owner))
        listed = client.get(_definitions(job_id), headers=_headers(owner))
        assert detect.status_code == 409, detect.text
        assert create.status_code == 409, create.text
        assert patch.status_code == 409, patch.text
        assert delete.status_code == 409, delete.text
        assert detect.json()["detail"]["code"] == "mapping_locked"
        assert create.json()["detail"]["code"] == "mapping_locked"
        assert patch.json()["detail"]["code"] == "mapping_locked"
        assert delete.json()["detail"]["code"] == "mapping_locked"
        assert listed.status_code == 200, listed.text
        session.refresh(job)


def test_successful_patch_deletes_the_resolution_and_a_failed_patch_keeps_it(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    resolved = client.post(f"/api/v1/imports/{job_id}/relationships", headers=_headers(owner))
    assert resolved.status_code == 200, resolved.text
    manager = _fk(_list(client, owner, job_id), "employee", "manager_id")

    rejected = client.patch(
        _definitions(job_id, manager["id"]),
        headers=_headers(owner),
        json={"cardinality": "one_to_one"},
    )
    session.expire_all()

    assert rejected.status_code == 400
    assert rejected.json()["detail"]["code"] == "cardinality_uniqueness_missing"
    assert _count(session, RelationshipResolution, job_id) == 1

    approved = client.patch(
        _definitions(job_id, manager["id"]),
        headers=_headers(owner),
        json={"status": "approved"},
    )
    session.expire_all()

    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert _count(session, RelationshipResolution, job_id) == 0


def test_evidence_only_detect_keeps_the_resolution_snapshot(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    resolved = client.post(f"/api/v1/imports/{job_id}/relationships", headers=_headers(owner))
    assert resolved.status_code == 200, resolved.text

    again = client.post(_definitions(job_id) + "/detect", headers=_headers(owner), json={})
    session.expire_all()

    assert again.status_code == 200, again.text
    assert _count(session, RelationshipResolution, job_id) == 1


def test_validate_requires_detection_and_does_not_write_links(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    missing = client.post(_definitions(job_id) + "/validate", headers=_headers(owner), json={})
    assert missing.status_code == 409, missing.text
    assert missing.json()["detail"]["code"] == "relationships_not_detected"
    assert _count(session, RelationshipLink) == 0

    _detect(client, owner, job_id)
    checked = client.post(_definitions(job_id) + "/validate", headers=_headers(owner), json={})
    session.expire_all()

    assert checked.status_code == 200, checked.text
    assert checked.json()["detected"] is True
    assert _count(session, RelationshipLink) == 0


def test_validate_replaces_stale_issues_without_dropping_the_resolution(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    resolved = client.post(f"/api/v1/imports/{job_id}/relationships", headers=_headers(owner))
    assert resolved.status_code == 200, resolved.text
    edge = _fk(_list(client, owner, job_id), "hr_request", "employee_id")
    stored = session.get(ImportRelationshipDefinition, UUID(edge["id"]))
    assert stored is not None
    snapshot = (
        stored.origin,
        stored.status,
        stored.cardinality,
        stored.source_entity,
        stored.source_field,
        stored.target_entity,
        stored.target_field,
        dict(stored.evidence),
        stored.parent_definition_id,
    )
    stored.validation = {
        "valid": False,
        "issues": [{"code": "stale", "severity": "error", "message": "stale"}],
    }
    session.commit()
    links_before = _count(session, RelationshipLink)

    checked = client.post(_definitions(job_id) + "/validate", headers=_headers(owner), json={})
    again = client.post(_definitions(job_id) + "/validate", headers=_headers(owner), json={})
    session.expire_all()

    assert checked.status_code == 200, checked.text
    assert again.json() == checked.json()
    refreshed = _fk(checked.json(), "hr_request", "employee_id")
    assert refreshed["validation"] == {"valid": True, "issues": []}
    assert refreshed["status"] == "trusted"
    assert refreshed["origin"] == "registry"
    assert _count(session, RelationshipResolution, job_id) == 1
    assert _count(session, RelationshipLink) == links_before
    current = session.get(ImportRelationshipDefinition, stored.id)
    assert current is not None
    assert (
        current.origin,
        current.status,
        current.cardinality,
        current.source_entity,
        current.source_field,
        current.target_entity,
        current.target_field,
        dict(current.evidence),
        current.parent_definition_id,
    ) == snapshot


def test_get_does_not_recompute_validation(client, session, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    edge = _fk(_list(client, owner, job_id), "hr_request", "employee_id")
    stored = session.get(ImportRelationshipDefinition, UUID(edge["id"]))
    assert stored is not None
    stale = {"valid": False, "issues": [{"code": "stale", "severity": "error", "message": "stale"}]}
    stored.validation = stale
    session.commit()

    listed = client.get(_definitions(job_id), headers=_headers(owner))
    session.expire_all()

    assert listed.status_code == 200, listed.text
    assert _fk(listed.json(), "hr_request", "employee_id")["validation"] == stale
    current = session.get(ImportRelationshipDefinition, stored.id)
    assert current is not None
    assert current.validation == stale


def test_validate_is_workspace_scoped(client, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    other = _workspace(client, "Other")

    denied = client.post(_definitions(job_id) + "/validate", headers=_headers(other), json={})

    assert denied.status_code == 404
    assert denied.json()["detail"]["code"] == "import_not_found"


def test_approval_uses_recomputed_validation(client, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    created = client.post(_definitions(job_id), headers=_headers(owner), json=INVOICE)
    assert created.status_code == 200, created.text
    assert created.json()["validation"]["valid"] is False
    assert created.json()["validation"]["issues"][0]["code"] == "foreign_key_field_unavailable"

    approved = client.patch(
        _definitions(job_id, created.json()["id"]),
        headers=_headers(owner),
        json={"status": "approved"},
    )
    listed = _list(client, owner, job_id)

    assert approved.status_code == 400, approved.text
    assert approved.json()["detail"]["code"] == "relationship_invalid"
    stored = _fk(listed, "invoice", "client_id")
    assert stored["status"] == "suggested"
    assert stored["origin"] == "user"


def test_reconfirmation_discards_relationship_configuration(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, _workbook(), "operations.xlsx")
    decisions = _accept(created)
    job_id = created["job_id"]
    _confirm(client, owner, job_id, decisions)
    detected = _detect(client, owner, job_id)
    assert detected["detected"] is True
    assert detected["definitions"]
    manager = _fk(detected, "employee", "manager_id")
    approved = client.patch(
        _definitions(job_id, manager["id"]),
        headers=_headers(owner),
        json={"status": "approved"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["confirmed_by"] == "user"
    before = _list(client, owner, job_id)
    claim = _fk(before, "approval", "expense_claim_id")
    approver = _fk(before, "approval", "approver_employee_id")
    parent = client.post(_definitions(job_id), headers=_headers(owner), json=_many("expense_claim", "employee"))
    assert parent.status_code == 200, parent.text
    assert parent.json()["role"] == "many_to_many"
    assert set(parent.json()["leg_definition_ids"]) == {claim["id"], approver["id"]}
    approved_parent = client.patch(
        _definitions(job_id, parent.json()["id"]),
        headers=_headers(owner),
        json={"status": "approved"},
    )
    assert approved_parent.status_code == 200, approved_parent.text
    resolved = client.post(f"/api/v1/imports/{job_id}/relationships", headers=_headers(owner))
    assert resolved.status_code == 200, resolved.text
    preview = client.post(f"/api/v1/imports/{job_id}/preview", headers=_headers(owner))
    assert preview.status_code == 200, preview.text
    session.expire_all()
    old_definition_ids = {
        row.id
        for row in session.scalars(
            select(ImportRelationshipDefinition).where(ImportRelationshipDefinition.job_id == UUID(job_id))
        )
    }
    old_detection_ids = {
        row.id
        for row in session.scalars(
            select(ImportRelationshipDetection).where(ImportRelationshipDetection.job_id == UUID(job_id))
        )
    }
    assert old_definition_ids
    assert len(old_detection_ids) == 1
    assert _count(session, RelationshipResolution, job_id) == 1
    assert _count(session, ImportPreview, job_id) == 1
    stored_parent = session.get(ImportRelationshipDefinition, UUID(parent.json()["id"]))
    stored_claim = session.get(ImportRelationshipDefinition, UUID(claim["id"]))
    stored_approver = session.get(ImportRelationshipDefinition, UUID(approver["id"]))
    assert stored_parent is not None and stored_parent.role.value == "many_to_many"
    assert stored_claim is not None and stored_claim.role.value == "junction_fk"
    assert stored_claim.prior_direct is not None
    assert stored_approver is not None and stored_approver.role.value == "junction_fk"
    assert stored_approver.prior_direct is not None

    again = _confirm(client, owner, job_id, decisions)
    listed = client.get(_definitions(job_id), headers=_headers(owner))
    current = client.get(f"/api/v1/imports/{job_id}/relationships", headers=_headers(owner))
    missing_preview = client.get(f"/api/v1/imports/{job_id}/preview", headers=_headers(owner))
    session.expire_all()

    assert again["mapping_revision"] == 2
    assert listed.status_code == 200, listed.text
    assert listed.json()["detected"] is False
    assert listed.json()["definitions"] == []
    assert listed.json()["mapping_revision"] == 2
    assert current.status_code == 404
    assert current.json()["detail"]["code"] == "relationships_not_resolved"
    assert missing_preview.status_code == 404
    assert missing_preview.json()["detail"]["code"] == "preview_not_found"
    assert _count(session, ImportRelationshipDefinition, job_id) == 0
    assert _count(session, ImportRelationshipDetection, job_id) == 0
    assert _count(session, RelationshipResolution, job_id) == 0
    assert _count(session, ImportPreview, job_id) == 0
    assert _parent_count(session, job_id) == 0
    for definition_id in old_definition_ids:
        assert session.get(ImportRelationshipDefinition, definition_id) is None
    for detection_id in old_detection_ids:
        assert session.get(ImportRelationshipDetection, detection_id) is None

    refreshed = _detect(client, owner, job_id)
    session.expire_all()
    assert refreshed["detected"] is True
    assert refreshed["mapping_revision"] == 2
    assert refreshed["definitions"]
    assert _count(session, ImportRelationshipDetection, job_id) == 1
    new_detection_ids = {
        row.id
        for row in session.scalars(
            select(ImportRelationshipDetection).where(ImportRelationshipDetection.job_id == UUID(job_id))
        )
    }
    new_definition_ids = {
        row.id
        for row in session.scalars(
            select(ImportRelationshipDefinition).where(ImportRelationshipDefinition.job_id == UUID(job_id))
        )
    }
    assert new_detection_ids.isdisjoint(old_detection_ids)
    assert new_definition_ids.isdisjoint(old_definition_ids)
    assert all(item["role"] != "many_to_many" for item in refreshed["definitions"])
    assert all(item["role"] != "junction_fk" for item in refreshed["definitions"])
    fresh_manager = _fk(refreshed, "employee", "manager_id")
    fresh_claim = _fk(refreshed, "approval", "expense_claim_id")
    fresh_approver = _fk(refreshed, "approval", "approver_employee_id")
    assert fresh_manager["status"] == "trusted"
    assert fresh_manager["confirmed_by"] == "system"
    assert fresh_manager["user_modified"] is False
    assert fresh_claim["role"] == "direct"
    assert fresh_approver["role"] == "direct"
    assert "prior_direct" not in refreshed


def test_failed_reconfirmation_rolls_back_relationship_cleanup(client, session, temp_dir, monkeypatch):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, _workbook(), "operations.xlsx")
    decision_rows = _accept(created)
    job_id = created["job_id"]
    _confirm(client, owner, job_id, decision_rows)
    _detect(client, owner, job_id)
    manager = _fk(_list(client, owner, job_id), "employee", "manager_id")
    approved = client.patch(
        _definitions(job_id, manager["id"]),
        headers=_headers(owner),
        json={"status": "approved"},
    )
    assert approved.status_code == 200, approved.text
    parent = client.post(_definitions(job_id), headers=_headers(owner), json=_many("expense_claim", "employee"))
    assert parent.status_code == 200, parent.text
    approved_parent = client.patch(
        _definitions(job_id, parent.json()["id"]),
        headers=_headers(owner),
        json={"status": "approved"},
    )
    assert approved_parent.status_code == 200, approved_parent.text
    resolved = client.post(f"/api/v1/imports/{job_id}/relationships", headers=_headers(owner))
    assert resolved.status_code == 200, resolved.text
    preview = client.post(f"/api/v1/imports/{job_id}/preview", headers=_headers(owner))
    assert preview.status_code == 200, preview.text
    session.expire_all()
    definition_ids = {
        row.id
        for row in session.scalars(
            select(ImportRelationshipDefinition).where(ImportRelationshipDefinition.job_id == UUID(job_id))
        )
    }
    detection_id = session.scalar(
        select(ImportRelationshipDetection.id).where(ImportRelationshipDetection.job_id == UUID(job_id))
    )
    resolution_id = session.scalar(
        select(RelationshipResolution.id).where(RelationshipResolution.job_id == UUID(job_id))
    )
    preview_id = session.scalar(select(ImportPreview.id).where(ImportPreview.job_id == UUID(job_id)))
    stored_manager = session.get(ImportRelationshipDefinition, UUID(manager["id"]))
    stored_parent = session.get(ImportRelationshipDefinition, UUID(parent.json()["id"]))
    legs = list(
        session.scalars(
            select(ImportRelationshipDefinition).where(
                ImportRelationshipDefinition.parent_definition_id == UUID(parent.json()["id"])
            )
        )
    )
    assert stored_manager is not None and stored_manager.status.value == "approved"
    assert stored_parent is not None
    assert len(legs) == 2
    assert all(leg.role.value == "junction_fk" and leg.prior_direct is not None for leg in legs)
    revision_before = session.get(ImportJob, UUID(job_id)).mapping_revision
    assert revision_before == 1
    decisions = tuple(
        MappingDecision(
            sheet_name=item["sheet_name"],
            source_field=item["source_field"],
            disposition=item["disposition"],
            canonical_field=item["canonical_field"],
        )
        for item in decision_rows
    )
    original_flush = confirmation._flush
    observed_empty = {"count": 0}

    def fail_after_relationship_delete(db_session):
        remaining = db_session.scalar(
            select(func.count())
            .select_from(ImportRelationshipDefinition)
            .where(ImportRelationshipDefinition.job_id == UUID(job_id))
        )
        if remaining == 0:
            observed_empty["count"] += 1
            raise RuntimeError("forced")
        return original_flush(db_session)

    monkeypatch.setattr(confirmation, "_flush", fail_after_relationship_delete)
    with pytest.raises(RuntimeError, match="forced"):
        confirm_mappings(session, UUID(owner["id"]), UUID(job_id), decisions, False)
    session.rollback()
    session.expire_all()

    assert observed_empty["count"] == 1
    assert session.get(ImportJob, UUID(job_id)).mapping_revision == revision_before
    assert {
        row.id
        for row in session.scalars(
            select(ImportRelationshipDefinition).where(ImportRelationshipDefinition.job_id == UUID(job_id))
        )
    } == definition_ids
    assert (
        session.scalar(
            select(ImportRelationshipDetection.id).where(ImportRelationshipDetection.job_id == UUID(job_id))
        )
        == detection_id
    )
    assert session.scalar(select(RelationshipResolution.id).where(RelationshipResolution.job_id == UUID(job_id))) == (
        resolution_id
    )
    assert session.scalar(select(ImportPreview.id).where(ImportPreview.job_id == UUID(job_id))) == preview_id
    restored_manager = session.get(ImportRelationshipDefinition, UUID(manager["id"]))
    restored_parent = session.get(ImportRelationshipDefinition, UUID(parent.json()["id"]))
    restored_legs = list(
        session.scalars(
            select(ImportRelationshipDefinition).where(
                ImportRelationshipDefinition.parent_definition_id == UUID(parent.json()["id"])
            )
        )
    )
    assert restored_manager is not None
    assert restored_manager.status.value == "approved"
    assert restored_manager.confirmed_by.value == "user"
    assert restored_parent is not None
    assert restored_parent.role.value == "many_to_many"
    assert len(restored_legs) == 2
    assert all(leg.role.value == "junction_fk" and leg.prior_direct is not None for leg in restored_legs)
    listed = _list(client, owner, job_id)
    assert listed["detected"] is True
    assert listed["mapping_revision"] == 1
    assert _fk(listed, "employee", "manager_id")["status"] == "approved"


def test_attached_leg_cannot_be_edited_directly(client, temp_dir):
    owner, job_id = _confirmed(client)
    _detect(client, owner, job_id)
    parent = client.post(_definitions(job_id), headers=_headers(owner), json=_many("expense_claim", "employee"))
    assert parent.status_code == 200, parent.text
    leg = _fk(_list(client, owner, job_id), "approval", "expense_claim_id")

    patched = client.patch(
        _definitions(job_id, leg["id"]),
        headers=_headers(owner),
        json={"status": "approved"},
    )
    removed = client.delete(_definitions(job_id, leg["id"]), headers=_headers(owner))

    assert patched.status_code == 400, patched.text
    assert removed.status_code == 400, removed.text
    assert patched.json()["detail"]["code"] == "relationship_managed_by_parent"
    assert removed.json()["detail"]["code"] == "relationship_managed_by_parent"


def _many(source: str, target: str) -> dict:
    fields = {"expense_claim": "expense_claim_id", "employee": "employee_id"}
    return {
        "source_entity": source,
        "source_field": fields[source],
        "target_entity": target,
        "target_field": fields[target],
        "cardinality": "many_to_many",
        "junction_entity": "approval",
    }


def _confirmed(client) -> tuple[dict, str]:
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, _workbook(), "operations.xlsx")
    _confirm(client, owner, created["job_id"], _accept(created))
    return owner, created["job_id"]


def _detect(client, owner: dict, job_id: str) -> dict:
    response = client.post(_definitions(job_id) + "/detect", headers=_headers(owner), json={})
    assert response.status_code == 200, response.text
    return response.json()


def _list(client, owner: dict, job_id: str) -> dict:
    response = client.get(_definitions(job_id), headers=_headers(owner))
    assert response.status_code == 200, response.text
    return response.json()


def _definitions(job_id: str, definition_id: str | None = None) -> str:
    path = f"/api/v1/imports/{job_id}/relationship-definitions"
    if definition_id is None:
        return path
    return f"{path}/{definition_id}"


def _fk(body: dict, entity: str, field: str) -> dict:
    for item in body["definitions"]:
        if item["fk_entity"] == entity and item["fk_field"] == field:
            return item
    raise AssertionError(f"missing {entity}.{field}")


def _count(session, model, job_id: str | None = None) -> int:
    query = select(func.count()).select_from(model)
    if job_id is not None:
        query = query.where(model.job_id == UUID(job_id))
    return int(session.scalar(query) or 0)


def _fk_count(session, job_id: str, entity: str, field: str) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(ImportRelationshipDefinition)
            .where(
                ImportRelationshipDefinition.job_id == UUID(job_id),
                ImportRelationshipDefinition.fk_entity == entity,
                ImportRelationshipDefinition.fk_field == field,
            )
        )
        or 0
    )


def _parent_count(session, job_id: str) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(ImportRelationshipDefinition)
            .where(
                ImportRelationshipDefinition.job_id == UUID(job_id),
                ImportRelationshipDefinition.role == RelationshipDefinitionRole.MANY_TO_MANY,
            )
        )
        or 0
    )


def _workbook() -> bytes:
    book = Workbook()
    people = book.active
    people.title = "Employees"
    people.append(["employee_id", "manager_id"])
    people.append(["E1", None])
    people.append(["E2", "E1"])
    requests = book.create_sheet("HR Requests")
    requests.append(["hr_request_id", "employee_id"])
    requests.append(["R1", "E1"])
    expenses = book.create_sheet("Expenses")
    expenses.append(["expense_claim_id", "employee_id"])
    expenses.append(["C1", "E1"])
    approvals = book.create_sheet("Approvals")
    approvals.append(["approval_id", "expense_claim_id", "approver_employee_id"])
    approvals.append(["A1", "C1", "E2"])
    payload = BytesIO()
    book.save(payload)
    book.close()
    return payload.getvalue()


def _workspace(client, name: str) -> dict:
    response = client.post("/api/v1/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _headers(workspace: dict) -> dict[str, str]:
    return {"X-Workspace-Id": workspace["id"]}


def _upload(client, workspace: dict, payload: bytes, filename: str):
    response = client.post(
        "/api/v1/imports",
        headers=_headers(workspace),
        files={"file": (filename, payload, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _confirm(client, workspace: dict, job_id: str, decisions: list[dict]) -> dict:
    response = client.put(
        f"/api/v1/imports/{job_id}/mappings",
        headers=_headers(workspace),
        json={"allow_partial": False, "decisions": decisions},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _accept(created: dict) -> list[dict]:
    decisions = []
    for sheet in created["suggestions"]:
        grouped: dict[str, dict] = {}
        for suggestion in sheet["suggestions"]:
            current = grouped.get(suggestion["source_field"])
            if current is None or suggestion["confidence"] > current["confidence"]:
                grouped[suggestion["source_field"]] = suggestion
        for suggestion in grouped.values():
            decisions.append(
                {
                    "sheet_name": sheet["sheet_name"],
                    "source_field": suggestion["source_field"],
                    "disposition": suggestion["disposition"],
                    "canonical_field": suggestion["canonical_field"],
                }
            )
    return decisions
