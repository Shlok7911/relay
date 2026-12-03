"""Relationship resolution API, isolation, invalidation, and locking."""

from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from relay.ingestion.confirmation import MappingDecision, confirm_mappings
from relay.ingestion.relationship_store import ResolutionError, resolve_job
from relay.ingestion.storage import configured_temp_root
from relay.models import ImportIssue, ImportJob, RelationshipResolution, UploadedDataset
from relay.models.enums import IssueOrigin, IssueSeverity

PEOPLE = b"employee_id,manager_id,job_level\nE1,,L1\nE2,E1,L4\n"


def test_resolution_reports_links_order_and_issues(client, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, _workbook(), "operations.xlsx")
    confirmed = _confirm(client, owner, created["job_id"], _accept(created))

    resolved = client.post(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(owner),
    )
    listed = client.get(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(owner),
    )
    links = client.get(
        f"/api/v1/imports/{created['job_id']}/relationships/links",
        headers=_headers(owner),
        params={"status": "missing"},
    )
    issues = client.get(
        f"/api/v1/imports/{created['job_id']}/issues",
        headers=_headers(owner),
    )

    assert resolved.status_code == 200, resolved.text
    body = resolved.json()
    assert body["mapping_revision"] == confirmed["mapping_revision"] == 1
    assert body["scope"] == "dataset"
    assert body["dependency_order"] == ["employee", "expense_claim"]
    assert body["resolved_count"] == 2
    assert body["missing_count"] == 1
    assert body["ready_for_import"] is False
    assert listed.json() == body
    assert links.json()["total"] == 1
    assert links.json()["links"][0]["reference_value"] == "E9"
    assert links.json()["links"][0]["status"] == "missing"
    assert any(issue["code"] == "missing_reference" and issue["blocks_commit"] for issue in issues.json()["issues"])


def test_another_workspace_cannot_read_or_resolve(client, temp_dir):
    owner = _workspace(client, "Acme")
    other = _workspace(client, "Other")
    created = _upload(client, owner, PEOPLE, "people.csv")
    _confirm(client, owner, created["job_id"], _accept(created))
    client.post(f"/api/v1/imports/{created['job_id']}/relationships", headers=_headers(owner))

    denied = client.get(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(other),
    )
    denied_post = client.post(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(other),
    )

    assert denied.status_code == 404
    assert denied_post.status_code == 404
    assert denied.json()["detail"]["code"] == "import_not_found"


def test_reconfirmation_deletes_relationship_and_ingestion_issues(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, PEOPLE, "people.csv")
    decisions = _accept(created)
    _confirm(client, owner, created["job_id"], decisions)
    posted = client.post(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(owner),
    )
    assert posted.status_code == 200, posted.text
    job = session.get(ImportJob, UUID(created["job_id"]))
    assert job is not None
    session.add(
        ImportIssue(
            job_id=job.id,
            workspace_id=job.workspace_id,
            mapping_revision=job.mapping_revision,
            severity=IssueSeverity.WARNING,
            code="formula_blank",
            message="A formula cell was stored as blank.",
            origin=IssueOrigin.INGESTION,
        )
    )
    session.commit()

    again = _confirm(client, owner, created["job_id"], decisions)
    current = client.get(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(owner),
    )
    issues = client.get(f"/api/v1/imports/{created['job_id']}/issues", headers=_headers(owner))

    assert again["mapping_revision"] == 2
    assert current.status_code == 404
    assert current.json()["detail"]["code"] == "relationships_not_resolved"
    assert issues.json()["issues"] == []
    assert session.scalar(select(func.count()).select_from(RelationshipResolution)) == 0


def test_checksum_mismatch_writes_nothing(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, PEOPLE, "people.csv")
    _confirm(client, owner, created["job_id"], _accept(created))
    dataset = session.scalar(select(UploadedDataset).where(UploadedDataset.job_id == UUID(created["job_id"])))
    assert dataset is not None
    (temp_dir / dataset.storage_key).write_bytes(b"employee_id,manager_id\nZ9,Z8\n")

    response = client.post(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(owner),
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "source_unavailable"
    assert session.scalar(select(func.count()).select_from(RelationshipResolution)) == 0


def test_stale_revision_is_not_stored(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, PEOPLE, "people.csv")
    _confirm(client, owner, created["job_id"], _accept(created))

    with pytest.raises(ResolutionError) as caught:
        resolve_job(
            session,
            UUID(owner["id"]),
            UUID(created["job_id"]),
            configured_temp_root(),
            expected_revision=0,
        )
    session.rollback()

    assert caught.value.code == "mapping_revision_conflict"
    assert session.scalar(select(func.count()).select_from(RelationshipResolution)) == 0


def test_failed_replacement_keeps_the_previous_snapshot(client, session, temp_dir, monkeypatch):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, PEOPLE, "people.csv")
    _confirm(client, owner, created["job_id"], _accept(created))
    resolve_job(session, UUID(owner["id"]), UUID(created["job_id"]), configured_temp_root())
    session.commit()
    original = session.scalar(select(RelationshipResolution.id))
    original_flush = session.flush
    calls = {"count": 0}

    def fail_after_delete(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] > 1:
            raise RuntimeError("forced")
        return original_flush(*args, **kwargs)

    monkeypatch.setattr(session, "flush", fail_after_delete)
    with pytest.raises(RuntimeError, match="forced"):
        resolve_job(session, UUID(owner["id"]), UUID(created["job_id"]), configured_temp_root())
    session.rollback()

    assert session.scalar(select(RelationshipResolution.id)) == original


def test_confirmation_waits_for_the_resolution_lock(client, database, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, PEOPLE, "people.csv")
    decisions = tuple(
        MappingDecision(
            sheet_name=item["sheet_name"],
            source_field=item["source_field"],
            disposition=item["disposition"],
            canonical_field=item["canonical_field"],
        )
        for item in _accept(created)
    )
    _confirm(client, owner, created["job_id"], [decision.__dict__ for decision in decisions])
    job_id = UUID(created["job_id"])
    workspace_id = UUID(owner["id"])
    holder = Session(database)
    waiter = Session(database)
    try:
        resolve_job(holder, workspace_id, job_id, configured_temp_root())
        waiter.execute(text("SET lock_timeout = '400ms'"))
        with pytest.raises(OperationalError):
            confirm_mappings(waiter, workspace_id, job_id, decisions, False)
        waiter.rollback()
        holder.commit()
        confirm_mappings(waiter, workspace_id, job_id, decisions, False)
        waiter.commit()
        stored = waiter.scalar(select(func.count()).select_from(RelationshipResolution))
        revision = waiter.scalar(select(ImportJob.mapping_revision).where(ImportJob.id == job_id))
    finally:
        holder.close()
        waiter.close()

    assert stored == 0
    assert revision == 2


def _workbook() -> bytes:
    from io import BytesIO

    from openpyxl import Workbook

    book = Workbook()
    people = book.active
    people.title = "Employees"
    people.append(["employee_id", "manager_id"])
    people.append(["E1", None])
    people.append(["E2", "E1"])
    claims = book.create_sheet("Expenses")
    claims.append(["expense_claim_id", "employee_id"])
    claims.append(["C1", "E1"])
    claims.append(["C2", "E9"])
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


def _upload(client, workspace: dict, payload: bytes, filename: str = "staff.csv"):
    response = client.post(
        "/api/v1/imports",
        headers=_headers(workspace),
        files={"file": (filename, payload, "text/csv")},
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
