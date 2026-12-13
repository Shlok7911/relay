"""Mapping confirmation, profile versions, drift, and rollback."""

import threading
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from relay.ingestion.confirmation import (
    ConfirmationError,
    MappingDecision,
    _flush,
    confirm_mappings,
    save_mapping_profile,
)
from relay.models import FieldMapping, ImportPreview, MappingProfile, SchemaVersion, Workspace
from relay.models.enums import FieldDisposition, MappingOrigin, MappingProfileStatus

STAFF = b"employee_id,department\nE1,Finance\nE2,Operations\n"
STAFF_WITH_CUSTOM = b"employee_id,department,badge_color\nE1,Finance,blue\nE2,Operations,red\n"
RENAMED = b"employee_id,division\nE1,Finance\nE2,Operations\n"
DATED = b"employee_id,department\nE1,2024-01-02\nE2,2024-03-04\n"
LINKED = (
    b"employee_id,manager_id\n"
    b"E1,E1\nE2,E2\nE3,E3\nE4,E1\nE5,E2\n"
)
UNLINKED = (
    b"employee_id,manager_id\n"
    b"E1,M1\nE2,M1\nE3,M1\nE4,M2\nE5,M2\n"
)
CONTRADICTION = b"employee_id,is_department_leader\nE1,2024-01-01\nE2,2024-02-02\n"
NOTES = b"snack\nchips\n"


def test_suggestions_can_be_read_after_upload(client, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, STAFF)

    listed = client.get(f"/api/v1/imports/{created['job_id']}/suggestions", headers=_headers(owner))

    assert listed.status_code == 200, listed.text
    assert _suggestion_map(listed.json()["suggestions"]) == _suggestion_map(created["suggestions"])


def test_accepting_a_suggestion_preserves_its_explanation_and_confidence(client, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, STAFF)
    decisions = _accept(created)
    decisions[0]["explanation"] = ["replaced by the client"]
    decisions[0]["rank_score"] = 0.01
    generated = _top(created, decisions[0]["source_field"])

    confirmed = _confirm(client, owner, created["job_id"], decisions)
    stored = _by_source(confirmed["mappings"])[decisions[0]["source_field"]]

    assert confirmed["status"] == "confirmed"
    assert confirmed["mapping_revision"] == 1
    assert stored["canonical_field"] == generated["canonical_field"]
    assert stored["rank_score"] == generated["confidence"]
    assert stored["explanation"] == generated["explanation"]
    assert stored["transform"] == generated["transform"]
    assert stored["origin"] == "synonym"
    job = client.get(f"/api/v1/imports/{created['job_id']}", headers=_headers(owner))
    assert job.json()["allow_partial"] is False


def test_manual_assignment_custom_and_ignore_are_stored_on_the_profile(client, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, STAFF_WITH_CUSTOM, "staff.csv")
    decisions = [
        _decision("staff", "employee_id", "map", "employee_id"),
        _decision("staff", "department", "map", "job_title"),
        _decision("staff", "badge_color", "custom", None),
    ]
    highest = _top(created, "department")

    confirmed = _confirm(client, owner, created["job_id"], decisions, allow_partial=True)
    stored = _by_source(confirmed["mappings"])

    assert stored["department"]["canonical_field"] == "job_title"
    assert stored["department"]["origin"] == "human"
    assert stored["department"]["rank_score"] == highest["confidence"]
    assert stored["department"]["explanation"] == highest["explanation"]
    assert stored["badge_color"]["disposition"] == "custom"
    assert stored["badge_color"]["canonical_field"] is None
    hidden = client.get("/api/v1/mapping-profiles", headers=_headers(owner))
    assert hidden.json()["profiles"] == []

    saved = _save(client, owner, created["job_id"], "Staff layout")
    saved_fields = _by_source(saved["mappings"])

    assert saved["version"] == 1
    assert saved["status"] == "active"
    assert saved["schema_version"] == "1.0.0"
    assert saved_fields["badge_color"]["disposition"] == "custom"
    assert saved_fields["badge_color"]["canonical_field"] is None
    ignored = _confirm(
        client,
        owner,
        _upload(client, owner, STAFF_WITH_CUSTOM)["job_id"],
        [
            _decision("staff", "employee_id", "map", "employee_id"),
            _decision("staff", "department", "ignore", None),
            _decision("staff", "badge_color", "custom", None),
        ],
    )
    ignored_fields = _by_source(ignored["mappings"])
    assert ignored_fields["department"]["disposition"] == "ignore"
    assert ignored_fields["department"]["canonical_field"] is None
    job = client.get(f"/api/v1/imports/{created['job_id']}", headers=_headers(owner))
    assert job.json()["allow_partial"] is True


def test_invalid_mappings_are_rejected_without_a_profile(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, STAFF)
    cases = [
        [_decision("staff", "employee_id", "map", "employee_id")],
        [
            _decision("staff", "employee_id", "map", "employee_id"),
            _decision("staff", "department", "map", "not_a_field"),
        ],
        [
            _decision("staff", "employee_id", "map", "employee_id"),
            _decision("staff", "department", "map", "employee_id"),
        ],
        [
            _decision("staff", "employee_id", "map", "employee_id"),
            _decision("staff", "department", "custom", "department"),
        ],
    ]
    for decisions in cases:
        response = client.put(
            f"/api/v1/imports/{created['job_id']}/mappings",
            headers=_headers(owner),
            json={"decisions": decisions},
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "invalid_mapping"

    notes = _upload(client, owner, NOTES, "notes.csv")
    unclassified = client.put(
        f"/api/v1/imports/{notes['job_id']}/mappings",
        headers=_headers(owner),
        json={"decisions": [_decision("notes", "snack", "map", "employee_id")]},
    )
    assert unclassified.status_code == 422
    assert unclassified.json()["detail"]["code"] == "invalid_mapping"

    contradiction = _upload(client, owner, CONTRADICTION)
    rejected = client.put(
        f"/api/v1/imports/{contradiction['job_id']}/mappings",
        headers=_headers(owner),
        json={
            "decisions": [
                _decision("staff", "employee_id", "map", "employee_id"),
                _decision("staff", "is_department_leader", "map", "is_department_leader"),
            ]
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["detail"]["code"] == "invalid_mapping"

    job = client.get(f"/api/v1/imports/{created['job_id']}", headers=_headers(owner))
    assert job.json()["mapping_revision"] == 0
    assert job.json()["mapping_profile_id"] is None
    assert session.scalar(select(func.count()).select_from(MappingProfile)) == 0


def test_confirmation_invalidates_previews_and_profiles_stay_in_the_workspace(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    other = _workspace(client, "Other Co")
    created = _upload(client, owner, STAFF)
    confirmed = _confirm(client, owner, created["job_id"], _accept(created))
    resolved = client.post(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(owner),
    )
    assert resolved.status_code == 200, resolved.text
    preview = client.post(
        f"/api/v1/imports/{created['job_id']}/preview",
        headers=_headers(owner),
    )
    assert preview.status_code == 200, preview.text
    session.expire_all()

    confirmed = _confirm(client, owner, created["job_id"], _accept(created))
    saved = _save(client, owner, created["job_id"], "Staff layout")

    assert session.scalar(select(func.count()).select_from(ImportPreview)) == 0
    listed = client.get("/api/v1/mapping-profiles", headers=_headers(owner))
    assert [item["id"] for item in listed.json()["profiles"]] == [saved["id"]]
    foreign = client.get("/api/v1/mapping-profiles", headers=_headers(other))
    assert foreign.json()["profiles"] == []
    stolen = client.post(
        "/api/v1/mapping-profiles",
        headers=_headers(other),
        json={"job_id": created["job_id"], "name": "Stolen"},
    )
    assert stolen.status_code == 404
    assert stolen.json()["detail"]["code"] == "import_not_found"
    hidden = client.put(
        f"/api/v1/imports/{created['job_id']}/mappings",
        headers=_headers(other),
        json={"decisions": _accept(created)},
    )
    assert hidden.status_code == 404
    reused = client.post(
        "/api/v1/imports",
        headers=_headers(other),
        data={"profile_id": saved["id"]},
        files={"file": ("staff.csv", STAFF, "text/csv")},
    )
    assert reused.status_code == 404
    assert reused.json()["detail"]["code"] == "profile_not_found"
    assert confirmed["mapping_revision"] == 2


def test_profile_reuse_and_structural_drift(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, STAFF)
    _confirm(client, owner, created["job_id"], _accept(created))
    saved = _save(client, owner, created["job_id"], "Staff layout")

    same = _upload(client, owner, STAFF, profile_id=saved["id"])
    assert same["status"] == "confirmed"
    assert same["fingerprint_matches"] is True
    assert same["drift"] == []
    assert same["saved_mappings"][0]["origin"] == "synonym"
    same_job = client.get(f"/api/v1/imports/{same['job_id']}", headers=_headers(owner))
    assert same_job.json()["mapping_revision"] == 1

    renamed = _upload(client, owner, RENAMED, profile_id=saved["id"])
    assert renamed["status"] == "needs_review"
    assert renamed["fingerprint_matches"] is False
    assert any(item["kind"] == "column_renamed" for item in renamed["drift"])
    assert renamed["saved_mappings"]
    renamed_job = client.get(f"/api/v1/imports/{renamed['job_id']}", headers=_headers(owner))
    assert renamed_job.json()["status"] == "needs_review"

    dated = _upload(client, owner, DATED, profile_id=saved["id"])
    assert dated["fingerprint_matches"] is True
    assert dated["status"] == "needs_review"
    assert any(item["kind"] == "type_changed" and item["source_field"] == "department" for item in dated["drift"])

    linked = _upload(client, owner, LINKED)
    _confirm(client, owner, linked["job_id"], _accept(linked))
    linked_profile = _save(client, owner, linked["job_id"], "Manager links")
    unlinked = _upload(client, owner, UNLINKED, profile_id=linked_profile["id"])
    assert unlinked["fingerprint_matches"] is True
    assert unlinked["status"] == "needs_review"
    assert any(item["kind"] == "relationship_removed" for item in unlinked["drift"])
    assert not any(item["kind"] == "relationship_added" for item in unlinked["drift"])

    profile = session.get(MappingProfile, UUID(saved["id"]))
    structure = {
        "sheets": [
            {
                **sheet,
                "classified_entity": "vendor" if sheet["name"] == "staff" else sheet["classified_entity"],
            }
            for sheet in profile.structure["sheets"]
        ],
        "relationship_candidates": list(profile.structure["relationship_candidates"]),
    }
    profile.structure = structure
    session.flush()
    reclassified = _upload(client, owner, STAFF, profile_id=saved["id"])
    assert reclassified["fingerprint_matches"] is True
    assert reclassified["status"] == "needs_review"
    assert any(item["kind"] == "classification_changed" for item in reclassified["drift"])


def test_versions_are_immutable_and_reused_by_exact_id(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, STAFF_WITH_CUSTOM)
    _confirm(client, owner, created["job_id"], _accept(created))
    first = _save(client, owner, created["job_id"], "Staff layout")
    original_id = UUID(first["id"])
    original_mapping = session.scalar(
        select(FieldMapping).where(
            FieldMapping.profile_id == original_id,
            FieldMapping.source_field == "employee_id",
        )
    )
    original_field = original_mapping.canonical_field
    original_mapping_id = original_mapping.id

    changed = _upload(client, owner, STAFF_WITH_CUSTOM)
    _confirm(
        client,
        owner,
        changed["job_id"],
        [
            _decision("staff", "employee_id", "map", "employee_id"),
            _decision("staff", "department", "map", "job_title"),
            _decision("staff", "badge_color", "ignore", None),
        ],
    )
    second = _save(client, owner, changed["job_id"], "Staff layout")

    assert second["version"] == 2
    assert second["id"] != first["id"]
    session.expire_all()
    preserved = session.get(FieldMapping, original_mapping_id)
    preserved_profile = session.get(MappingProfile, original_id)
    assert preserved.canonical_field == original_field
    assert preserved_profile.version == 1
    assert preserved_profile.status == MappingProfileStatus.ACTIVE
    assert preserved_profile.name == "Staff layout"
    listed = client.get("/api/v1/mapping-profiles", headers=_headers(owner))
    current = {item["version"]: item["current"] for item in listed.json()["profiles"] if item["name"] == "Staff layout"}
    assert current == {1: False, 2: True}

    reused = _upload(client, owner, STAFF_WITH_CUSTOM, profile_id=first["id"])
    assert reused["mapping_profile_id"] == first["id"]
    assert any(item["source_field"] == "badge_color" and item["disposition"] == "custom" for item in reused["saved_mappings"])

    same_job = _upload(client, owner, STAFF_WITH_CUSTOM)
    _confirm(client, owner, same_job["job_id"], _accept(same_job))
    again = _save(client, owner, same_job["job_id"], "Staff layout")
    assert again["id"] == first["id"]
    assert again["version"] == 1


def test_confirmation_rolls_back_when_the_transaction_does_not_commit(database, client, session, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, STAFF)
    decisions = tuple(
        MappingDecision(
            sheet_name=item["sheet_name"],
            source_field=item["source_field"],
            disposition=item["disposition"],
            canonical_field=item["canonical_field"],
        )
        for item in _accept(created)
    )
    db = Session(database, autoflush=False, expire_on_commit=False)
    try:
        with pytest.raises(RuntimeError):
            with db.begin():
                confirm_mappings(db, UUID(owner["id"]), UUID(created["job_id"]), decisions, False)
                raise RuntimeError("fail after flush")
    finally:
        db.close()

    job = client.get(f"/api/v1/imports/{created['job_id']}", headers=_headers(owner))
    assert job.json()["mapping_revision"] == 0
    assert job.json()["status"] == "received"
    assert session.scalar(select(func.count()).select_from(MappingProfile)) == 0
    assert session.scalar(select(func.count()).select_from(FieldMapping)) == 0


def test_disposition_constraint_rolls_back_the_profile(session):
    workspace = Workspace(name="Acme", slug=f"acme-{uuid4().hex[:8]}")
    version = SchemaVersion(version=f"test-{uuid4().hex[:8]}", document={"entities": []})
    session.add_all([workspace, version])
    session.flush()
    profile = MappingProfile(
        workspace_id=workspace.id,
        name="Broken",
        version=1,
        status=MappingProfileStatus.DRAFT,
        schema_version_id=version.id,
        structural_fingerprint="ab" * 32,
        structure={"sheets": [], "relationship_candidates": []},
    )
    session.add(profile)
    session.flush()
    session.add(
        FieldMapping(
            profile_id=profile.id,
            sheet_name="staff",
            source_field="employee_id",
            canonical_entity="employee",
            canonical_field=None,
            disposition=FieldDisposition.MAP,
            transform_spec=None,
            rank_score=0.95,
            explanation=["exact synonym"],
            origin=MappingOrigin.SYNONYM,
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()

    assert session.scalar(select(func.count()).select_from(MappingProfile)) == 0
    assert session.scalar(select(func.count()).select_from(FieldMapping)) == 0


def test_overlapping_saves_allocate_distinct_versions(database, client, temp_dir):
    owner = _workspace(client, "Acme")
    first = _upload(client, owner, STAFF)
    second = _upload(client, owner, b"employee_id,city\nE1,London\nE2,Paris\n")
    _confirm(client, owner, first["job_id"], _accept(first))
    _confirm(client, owner, second["job_id"], _accept(second))
    barrier = threading.Barrier(2)
    versions: list[int] = []
    errors: list[BaseException] = []

    def save(job_id: str) -> None:
        db = Session(database, autoflush=False, expire_on_commit=False)
        try:
            barrier.wait(timeout=10)
            saved = save_mapping_profile(db, UUID(owner["id"]), UUID(job_id), "Staff layout")
            db.commit()
            versions.append(saved.version)
        except Exception as exc:
            db.rollback()
            errors.append(exc)
        finally:
            db.close()

    threads = [
        threading.Thread(target=save, args=(first["job_id"],)),
        threading.Thread(target=save, args=(second["job_id"],)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    assert sorted(versions) == [1, 2]
    listed = client.get("/api/v1/mapping-profiles", headers=_headers(owner))
    assert sorted(item["version"] for item in listed.json()["profiles"]) == [1, 2]


def test_duplicate_version_constraint_rolls_back(session):
    workspace = Workspace(name="Acme", slug=f"acme-{uuid4().hex[:8]}")
    version = SchemaVersion(version=f"test-{uuid4().hex[:8]}", document={"entities": []})
    session.add_all([workspace, version])
    session.flush()
    fingerprint = "cd" * 32
    for _ in range(2):
        session.add(
            MappingProfile(
                workspace_id=workspace.id,
                name="Staff layout",
                version=1,
                status=MappingProfileStatus.ACTIVE,
                schema_version_id=version.id,
                structural_fingerprint=fingerprint,
                structure={"sheets": [], "relationship_candidates": []},
            )
        )
    with pytest.raises(ConfirmationError) as caught:
        _flush(session)
    assert caught.value.code == "profile_version_conflict"
    assert session.scalar(select(func.count()).select_from(MappingProfile)) == 0
    assert session.scalar(select(func.count()).select_from(Workspace)) == 0


def _workspace(client, name: str) -> dict:
    response = client.post("/api/v1/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _headers(workspace: dict) -> dict[str, str]:
    return {"X-Workspace-Id": workspace["id"]}


def _upload(client, workspace: dict, payload: bytes, filename: str = "staff.csv", profile_id: str | None = None):
    data = {} if profile_id is None else {"profile_id": profile_id}
    response = client.post(
        "/api/v1/imports",
        headers=_headers(workspace),
        data=data,
        files={"file": (filename, payload, "text/csv")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _confirm(client, workspace: dict, job_id: str, decisions: list[dict], allow_partial: bool = False) -> dict:
    response = client.put(
        f"/api/v1/imports/{job_id}/mappings",
        headers=_headers(workspace),
        json={"allow_partial": allow_partial, "decisions": decisions},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _save(client, workspace: dict, job_id: str, name: str) -> dict:
    response = client.post(
        "/api/v1/mapping-profiles",
        headers=_headers(workspace),
        json={"job_id": job_id, "name": name},
    )
    assert response.status_code == 201, response.text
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
                _decision(
                    sheet["sheet_name"],
                    suggestion["source_field"],
                    suggestion["disposition"],
                    suggestion["canonical_field"],
                )
            )
    return decisions


def _decision(sheet_name: str, source_field: str, disposition: str, canonical_field: str | None) -> dict:
    return {
        "sheet_name": sheet_name,
        "source_field": source_field,
        "disposition": disposition,
        "canonical_field": canonical_field,
    }


def _top(created: dict, source_field: str) -> dict:
    matches = [
        suggestion
        for sheet in created["suggestions"]
        for suggestion in sheet["suggestions"]
        if suggestion["source_field"] == source_field
    ]
    assert matches
    return max(matches, key=lambda suggestion: suggestion["confidence"])


def _by_source(mappings: list[dict]) -> dict[str, dict]:
    return {mapping["source_field"]: mapping for mapping in mappings}


def _suggestion_map(groups: list[dict]) -> dict:
    return {
        sheet["sheet_name"]: [
            (
                suggestion["source_field"],
                suggestion["canonical_field"],
                suggestion["disposition"],
                suggestion["confidence"],
                tuple(suggestion["explanation"]),
            )
            for suggestion in sheet["suggestions"]
        ]
        for sheet in groups
    }
