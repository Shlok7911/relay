"""Upload API, workspace isolation, and the sample workbook."""

import hashlib
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from sqlalchemy.orm import Session

from relay.core.config import get_settings
from relay.ingestion.fingerprint import structural_fingerprint
from relay.ingestion.pipeline import analyze_upload
from relay.models import FieldMapping, MappingProfile, SchemaVersion
from relay.models.enums import FieldDisposition, MappingOrigin, MappingProfileStatus

SAMPLE = (
    Path(__file__).resolve().parents[2]
    / "sample_data"
    / "Nexora_Relay_Operational_Data_v2.xlsx"
)
STAFF = b"employee_id,department\nE1,Finance\nE2,Finance\n"


def test_upload_returns_suggestions_and_hides_the_job_from_another_workspace(client, temp_dir):
    owner = _workspace(client, "Acme")
    other = _workspace(client, "Other Co")

    created = client.post(
        "/api/v1/imports",
        headers=_headers(owner),
        files={"file": ("staff.csv", STAFF, "text/csv")},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "received"
    assert body["filename"] == "staff.csv"
    assert body["sha256"] == hashlib.sha256(STAFF).hexdigest()
    assert body["fingerprint_matches"] is None
    assert body["saved_mappings"] == []
    assert body["sheets"][0]["name"] == "staff"
    assert body["sheets"][0]["classified_entity"] == "employee"
    assert body["sheets"][0]["columns"][0]["source_name"] == "employee_id"
    mapped = {
        item["source_field"]: item["canonical_field"]
        for item in body["suggestions"][0]["suggestions"]
        if item["disposition"] == "map"
    }
    assert mapped["employee_id"] == "employee_id"
    assert mapped["department"] == "department"
    assert all(item["explanation"] for item in body["suggestions"][0]["suggestions"])

    stored = list((temp_dir / owner["id"] / body["job_id"]).iterdir())
    assert len(stored) == 1
    assert stored[0].name != "staff.csv"
    assert stored[0].suffix == ".csv"

    job = client.get(f"/api/v1/imports/{body['job_id']}", headers=_headers(owner))
    assert job.status_code == 200, job.text
    summary = job.json()
    assert summary["status"] == "received"
    assert summary["sheet_count"] == 1
    assert summary["row_count"] == 2
    assert summary["column_count"] == 2

    sheets = client.get(f"/api/v1/imports/{body['job_id']}/sheets", headers=_headers(owner))
    assert sheets.status_code == 200, sheets.text
    assert sheets.json()["sheets"][0]["columns"][0]["source_name"] == "employee_id"

    hidden = client.get(f"/api/v1/imports/{body['job_id']}", headers=_headers(other))
    hidden_sheets = client.get(
        f"/api/v1/imports/{body['job_id']}/sheets",
        headers=_headers(other),
    )
    assert hidden.status_code == 404
    assert hidden.json()["detail"]["code"] == "import_not_found"
    assert hidden_sheets.status_code == 404

    mismatched = client.get(
        f"/api/v1/workspaces/{other['id']}",
        headers=_headers(owner),
    )
    assert mismatched.status_code == 404


def test_missing_or_unknown_workspace_header_is_rejected(client):
    missing = client.post(
        "/api/v1/imports",
        files={"file": ("staff.csv", STAFF, "text/csv")},
    )
    assert missing.status_code == 401
    assert missing.json()["detail"]["code"] == "workspace_required"

    unknown = client.get(
        f"/api/v1/imports/{uuid4()}",
        headers={"X-Workspace-Id": str(uuid4())},
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "workspace_not_found"


def test_upload_rejects_path_names_double_extensions_and_oversized_files(client, monkeypatch):
    owner = _workspace(client, "Acme")
    path_name = client.post(
        "/api/v1/imports",
        headers=_headers(owner),
        files={"file": ("../staff.csv", STAFF, "text/csv")},
    )
    doubled = client.post(
        "/api/v1/imports",
        headers=_headers(owner),
        files={"file": ("staff.csv.xlsx", STAFF, "text/csv")},
    )
    assert path_name.status_code == 400
    assert path_name.json()["detail"]["code"] == "filename_rejected"
    assert doubled.status_code == 400
    assert doubled.json()["detail"]["code"] == "double_extension"

    monkeypatch.setenv("UPLOAD_MAX_BYTES", "8")
    get_settings.cache_clear()
    oversized = client.post(
        "/api/v1/imports",
        headers=_headers(owner),
        files={"file": ("staff.csv", STAFF, "text/csv")},
    )
    assert oversized.status_code == 413
    assert oversized.json()["detail"]["code"] == "too_large"


def test_identity_mode_does_not_authorize_from_the_header(client, monkeypatch):
    owner = _workspace(client, "Acme")
    monkeypatch.setenv("AUTH_MODE", "identity")
    get_settings.cache_clear()

    response = client.get(f"/api/v1/workspaces/{owner['id']}", headers=_headers(owner))
    created = client.post("/api/v1/workspaces", json={"name": "Blocked"})

    assert response.status_code == 501
    assert response.json()["detail"]["code"] == "identity_not_implemented"
    assert created.status_code == 501


def test_blank_profile_id_is_treated_as_omitted(client):
    owner = _workspace(client, "Acme")

    response = client.post(
        "/api/v1/imports",
        headers=_headers(owner),
        data={"profile_id": ""},
        files={"file": ("staff.csv", STAFF, "text/csv")},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["mapping_profile_id"] is None
    assert body["fingerprint_matches"] is None
    assert body["status"] == "received"


def test_profile_fingerprint_mismatch_returns_the_saved_mapping(client, session: Session):
    owner = _workspace(client, "Acme")
    profile_id = _save_profile(
        session,
        owner["id"],
        structural_fingerprint([("staff", ["employee_id", "city"])]),
    )

    response = client.post(
        "/api/v1/imports",
        headers=_headers(owner),
        data={"profile_id": profile_id},
        files={"file": ("staff.csv", STAFF, "text/csv")},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "needs_review"
    assert body["fingerprint_matches"] is False
    assert body["mapping_profile_id"] == profile_id
    assert body["saved_mappings"][0]["source_field"] == "employee_id"
    assert body["saved_mappings"][0]["canonical_field"] == "employee_id"
    assert body["suggestions"][0]["suggestions"]


def test_matching_profile_fingerprint_keeps_the_job_received(client, session: Session):
    owner = _workspace(client, "Acme")
    profile_id = _save_profile(
        session,
        owner["id"],
        structural_fingerprint([("staff", ["employee_id", "department"])]),
    )

    response = client.post(
        "/api/v1/imports",
        headers=_headers(owner),
        data={"profile_id": profile_id},
        files={"file": ("staff.csv", STAFF, "text/csv")},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "received"
    assert body["fingerprint_matches"] is True
    assert body["structural_fingerprint"] == structural_fingerprint(
        [("staff", ["employee_id", "department"])]
    )
    assert body["saved_mappings"][0]["disposition"] == "map"


def test_profile_from_another_workspace_is_not_visible(client, session: Session):
    owner = _workspace(client, "Acme")
    other = _workspace(client, "Other Co")
    profile_id = _save_profile(
        session,
        other["id"],
        structural_fingerprint([("staff", ["employee_id", "department"])]),
    )

    response = client.post(
        "/api/v1/imports",
        headers=_headers(owner),
        data={"profile_id": profile_id},
        files={"file": ("staff.csv", STAFF, "text/csv")},
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "profile_not_found"


def test_sample_workbook_upload_is_workspace_scoped(client):
    if not SAMPLE.is_file():
        pytest.skip("sample workbook is not in sample_data")
    owner = _workspace(client, "Northstar")
    other = _workspace(client, "Elsewhere")
    payload = SAMPLE.read_bytes()
    expected = analyze_upload(payload, ".xlsx", SAMPLE.stem)

    created = client.post(
        "/api/v1/imports",
        headers=_headers(owner),
        files={
            "file": (
                SAMPLE.name,
                payload,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert [sheet["name"] for sheet in body["sheets"]] == [
        sheet.assessment.profile.sheet_name for sheet in expected.sheets
    ]
    assert len(body["suggestions"]) == len(expected.sheets)
    assert body["structural_fingerprint"] == expected.fingerprint()

    foreign = client.get(f"/api/v1/imports/{body['job_id']}/sheets", headers=_headers(other))
    assert foreign.status_code == 404

    sheets = client.get(f"/api/v1/imports/{body['job_id']}/sheets", headers=_headers(owner))
    assert sheets.status_code == 200, sheets.text
    assert [sheet["name"] for sheet in sheets.json()["sheets"]] == [
        sheet["name"] for sheet in body["sheets"]
    ]


def test_duplicate_workspace_names_get_distinct_slugs(client):
    first = _workspace(client, "Acme Ops")
    second = _workspace(client, "Acme Ops")

    assert first["slug"] == "acme-ops"
    assert second["slug"] == "acme-ops-2"
    assert first["id"] != second["id"]


def _workspace(client, name: str) -> dict:
    response = client.post("/api/v1/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _headers(workspace: dict) -> dict[str, str]:
    return {"X-Workspace-Id": workspace["id"]}


def _save_profile(session: Session, workspace_id: str, fingerprint: str) -> str:
    version = SchemaVersion(version=f"test-{uuid4().hex[:8]}", document={"entities": []})
    session.add(version)
    session.flush()
    profile = MappingProfile(
        workspace_id=UUID(workspace_id),
        name="Staff import",
        version=1,
        status=MappingProfileStatus.ACTIVE,
        schema_version_id=version.id,
        structural_fingerprint=fingerprint,
    )
    session.add(profile)
    session.flush()
    session.add(
        FieldMapping(
            profile_id=profile.id,
            sheet_name="staff",
            source_field="employee_id",
            canonical_entity="employee",
            canonical_field="employee_id",
            disposition=FieldDisposition.MAP,
            transform_spec=None,
            rank_score=0.95,
            explanation=["exact synonym"],
            origin=MappingOrigin.SYNONYM,
        )
    )
    session.flush()
    return str(profile.id)
