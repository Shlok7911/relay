"""Preview and transactional commit against Postgres."""

from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from relay.ingestion.commit import CommitError, commit_preview
from relay.ingestion.storage import configured_temp_root
from relay.registry.catalog import get_registry
from relay.models import Employee, ImportJob, ImportPreview, ImportProvenance
from relay.models.enums import ImportJobStatus
from relay.models.operational import Approval as ApprovalRow
from relay.models.operational import Client as ClientRow
from relay.models.operational import Invoice as InvoiceRow
from relay.models.operational import Meeting as MeetingRow
from relay.models.operational import VendorTicket as VendorTicketRow

PEOPLE = b"employee_id,employment_status\nE1,Active\n"


def test_preview_does_not_write_operational_rows(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, PEOPLE)
    _confirm(client, owner, created["job_id"], _accept(created))
    client.post(f"/api/v1/imports/{created['job_id']}/relationships", headers=_headers(owner))
    preview = client.post(f"/api/v1/imports/{created['job_id']}/preview", headers=_headers(owner))

    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["ready_to_commit"] is True
    assert body["insert_count"] == 1
    assert session.scalar(select(func.count()).select_from(Employee)) == 0
    listed = client.get(f"/api/v1/imports/{created['job_id']}/preview", headers=_headers(owner))
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert listed.json()["rows"][0]["source_identifier"] == "E1"
    other = _workspace(client, "Other")
    hidden = client.get(f"/api/v1/imports/{created['job_id']}/preview", headers=_headers(other))
    assert hidden.status_code == 404


def test_commit_is_idempotent_and_isolated(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    other = _workspace(client, "Other")
    created = _prepare(client, owner, PEOPLE)
    first = client.post(f"/api/v1/imports/{created['job_id']}/commit", headers=_headers(owner))
    assert first.status_code == 200, first.text
    assert first.json()["inserted_count"] == 1
    assert first.json()["status"] == "committed"
    again = client.post(f"/api/v1/imports/{created['job_id']}/commit", headers=_headers(owner))
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "already_committed"
    stored = client.get(f"/api/v1/imports/{created['job_id']}/commit", headers=_headers(owner))
    assert stored.status_code == 200
    assert stored.json()["inserted_count"] == 1
    hidden = client.post(f"/api/v1/imports/{created['job_id']}/commit", headers=_headers(other))
    assert hidden.status_code == 404
    employee = session.scalar(select(Employee).where(Employee.workspace_id == UUID(owner["id"])))
    assert employee is not None
    assert employee.employee_id == "E1"
    assert employee.employment_status == "active"
    assert session.scalar(select(func.count()).select_from(ImportProvenance)) == 1

    second = _prepare(client, owner, PEOPLE)
    blocked = client.post(f"/api/v1/imports/{second['job_id']}/commit", headers=_headers(owner))
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "preview_blocked"
    assert session.scalar(select(func.count()).select_from(Employee)) == 1

    elsewhere = _prepare(client, other, PEOPLE)
    allowed = client.post(f"/api/v1/imports/{elsewhere['job_id']}/commit", headers=_headers(other))
    assert allowed.status_code == 200, allowed.text
    assert session.scalar(select(func.count()).select_from(Employee)) == 2


def test_stale_preview_and_reconfirmation_do_not_commit(client, session, temp_dir):
    from relay.models import UploadedDataset

    owner = _workspace(client, "Acme")
    created = _prepare(client, owner, PEOPLE)
    _confirm(client, owner, created["job_id"], _accept(created))
    refused = client.post(f"/api/v1/imports/{created['job_id']}/commit", headers=_headers(owner))
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "preview_required"
    assert session.scalar(select(func.count()).select_from(Employee)) == 0

    created = _prepare(client, owner, PEOPLE)
    preview_id = session.scalar(select(ImportPreview.id).where(ImportPreview.job_id == UUID(created["job_id"])))
    dataset = session.scalar(select(UploadedDataset).where(UploadedDataset.job_id == UUID(created["job_id"])))
    assert dataset is not None
    (temp_dir / dataset.storage_key).write_bytes(b"employee_id\nZ9\n")
    changed = client.post(f"/api/v1/imports/{created['job_id']}/commit", headers=_headers(owner))
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "source_unavailable"
    assert session.scalar(select(func.count()).select_from(Employee)) == 0
    assert session.scalar(select(ImportPreview.id).where(ImportPreview.id == preview_id)) == preview_id


def test_failed_commit_keeps_the_preview_and_confirmed_status(client, session, temp_dir, monkeypatch):
    owner = _workspace(client, "Acme")
    created = _prepare(client, owner, PEOPLE)
    preview_id = session.scalar(select(ImportPreview.id))
    original_flush = session.flush
    calls = {"count": 0}

    def fail_during_insert(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] > 1:
            raise RuntimeError("forced")
        return original_flush(*args, **kwargs)

    monkeypatch.setattr(session, "flush", fail_during_insert)
    with pytest.raises(RuntimeError, match="forced"):
        commit_preview(session, UUID(owner["id"]), UUID(created["job_id"]), configured_temp_root())
    session.rollback()

    job = session.get(ImportJob, UUID(created["job_id"]))
    assert job is not None
    assert job.status == ImportJobStatus.CONFIRMED
    assert session.scalar(select(ImportPreview.id)) == preview_id
    assert session.scalar(select(func.count()).select_from(Employee)) == 0


def test_commit_waits_for_the_job_lock(client, database, temp_dir):
    owner = _workspace(client, "Acme")
    created = _prepare(client, owner, PEOPLE)
    job_id = UUID(created["job_id"])
    workspace_id = UUID(owner["id"])
    holder = Session(database)
    waiter = Session(database)
    try:
        holder.scalar(select(ImportJob.id).where(ImportJob.id == job_id).with_for_update())
        waiter.execute(text("SET lock_timeout = '400ms'"))
        with pytest.raises(OperationalError):
            commit_preview(waiter, workspace_id, job_id, configured_temp_root())
        waiter.rollback()
        holder.rollback()
        commit_preview(holder, workspace_id, job_id, configured_temp_root())
        holder.commit()
        with pytest.raises(CommitError) as caught:
            commit_preview(waiter, workspace_id, job_id, configured_temp_root())
        waiter.rollback()
    finally:
        holder.close()
        waiter.close()

    assert caught.value.code == "already_committed"


def test_nexora_workbook_previews_and_commits(client, session, temp_dir):
    backend_sample = (
        Path(__file__).resolve().parents[2] / "sample_data" / "Nexora_Relay_Operational_Data_v2.xlsx"
    )
    if not backend_sample.is_file():
        pytest.skip("Nexora workbook is not in the repository")
    owner = _workspace(client, "Northstar")
    created = _upload(client, owner, backend_sample.read_bytes(), backend_sample.name)
    assert _classified_entities(created) == {entity.key for entity in get_registry().entities}
    decisions = _legal_decisions(created)
    _confirm(client, owner, created["job_id"], decisions)
    resolved = client.post(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(owner),
    )
    assert resolved.status_code == 200, resolved.text
    preview = client.post(f"/api/v1/imports/{created['job_id']}/preview", headers=_headers(owner))
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["ready_to_commit"] is True
    assert body["insert_count"] == 1383
    assert body["reject_count"] == 0
    assert "Department_Leadership" in body["skipped_sheets"]
    assert "START_HERE" in body["skipped_sheets"]
    counts = {item["entity_type"]: item["count"] for item in body["entities"]}
    assert counts["employee"] == 60
    assert counts["approval"] == 300
    assert counts["payment"] == 53

    committed = client.post(f"/api/v1/imports/{created['job_id']}/commit", headers=_headers(owner))
    assert committed.status_code == 200, committed.text
    assert committed.json()["inserted_count"] == 1383
    repeat = client.post(f"/api/v1/imports/{created['job_id']}/commit", headers=_headers(owner))
    assert repeat.status_code == 409

    _assert_nexora_committed(session, UUID(owner["id"]))


def test_mutated_nexora_workbook_maps_renames_and_round_trips(client, session, temp_dir):
    mutated = (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "nexora"
        / "Nexora_Relay_Operational_Data_v2_mutated.xlsx"
    )
    if not mutated.is_file():
        pytest.skip("Mutated Nexora workbook is not in the repository")
    owner = _workspace(client, "Northstar Mutated")
    created = _upload(client, owner, mutated.read_bytes(), mutated.name)

    assert _classified_entities(created) == {entity.key for entity in get_registry().entities}
    employees = next(sheet for sheet in created["suggestions"] if sheet["sheet_name"] == "Employees")
    mapped = {
        item["source_field"]: item["canonical_field"]
        for item in employees["suggestions"]
        if item["disposition"] == "map"
    }
    assert mapped["Staff Code"] == "employee_id"
    assert mapped["Org Unit"] == "department"
    assert mapped["Reporting To"] == "manager_id"
    assert mapped["Grade"] == "job_level"

    _confirm(client, owner, created["job_id"], _legal_decisions(created))
    resolved = client.post(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(owner),
    )
    assert resolved.status_code == 200, resolved.text
    preview = client.post(f"/api/v1/imports/{created['job_id']}/preview", headers=_headers(owner))
    assert preview.status_code == 200, preview.text
    assert preview.json()["ready_to_commit"] is True
    assert preview.json()["insert_count"] == 1383

    page = client.get(
        f"/api/v1/imports/{created['job_id']}/preview",
        headers=_headers(owner),
        params={"sheet_name": "Employees", "limit": 5},
    )
    assert page.status_code == 200, page.text
    chief_row = next(row for row in page.json()["rows"] if row["source_identifier"] == "EMP-0001")
    fields = {field["name"]: field for field in chief_row["fields"]}
    assert fields["employee_id"]["source_field"] == "Staff Code"
    assert fields["employee_id"]["raw"] == "EMP-0001"
    assert fields["employee_id"]["value"] == "EMP-0001"
    assert fields["department"]["source_field"] == "Org Unit"
    assert fields["department"]["raw"] == "Executive Leadership"
    assert fields["manager_id"]["source_field"] == "Reporting To"
    assert fields["manager_id"]["raw"] == ""
    assert fields["manager_id"]["value"] is None
    assert fields["job_level"]["source_field"] == "Grade"
    assert fields["job_level"]["raw"] == "L10"
    assert fields["job_level"]["value"] == "L10"
    assert fields["employment_status"]["raw"] == "Active"
    assert fields["employment_status"]["value"] == "active"

    committed = client.post(f"/api/v1/imports/{created['job_id']}/commit", headers=_headers(owner))
    assert committed.status_code == 200, committed.text
    assert committed.json()["inserted_count"] == 1383

    _assert_nexora_committed(session, UUID(owner["id"]))


def _classified_entities(created: dict) -> set[str]:
    return {
        sheet["classified_entity"]
        for sheet in created["sheets"]
        if sheet["classified_entity"]
    }


def _assert_nexora_committed(session: Session, workspace_id: UUID) -> None:
    chief = session.scalar(
        select(Employee).where(Employee.workspace_id == workspace_id, Employee.employee_id == "EMP-0001")
    )
    report = session.scalar(
        select(Employee).where(Employee.workspace_id == workspace_id, Employee.employee_id == "EMP-0002")
    )
    assert chief is not None and report is not None
    assert chief.manager_id is None
    assert chief.department == "Executive Leadership"
    assert chief.job_level == "L10"
    assert chief.employment_status == "active"
    assert report.manager_id == "EMP-0001"
    assert report.department == "Customer Success"
    restricted = session.scalar(
        select(func.count())
        .select_from(Employee)
        .where(
            Employee.workspace_id == workspace_id,
            Employee.custom_attributes["hr_access_tier"].as_string() == "Restricted",
        )
    )
    assert restricted == 25
    ticket = session.scalar(
        select(VendorTicketRow).where(
            VendorTicketRow.workspace_id == workspace_id,
            VendorTicketRow.vendor_ticket_id == "VT-00005",
        )
    )
    assert ticket is not None
    assert ticket.custom_attributes["priority"] == "Critical"
    assert "Critical network outage" in ticket.custom_attributes["description"]
    assert ticket.assignee_employee_id is not None
    approval = session.scalar(
        select(ApprovalRow).where(
            ApprovalRow.workspace_id == workspace_id,
            ApprovalRow.approval_id == "APR-00012-M",
        )
    )
    assert approval is not None
    assert approval.expense_claim_id == "EXP-00012"
    assert approval.decided_on is None
    client_row = session.scalar(
        select(ClientRow).where(ClientRow.workspace_id == workspace_id, ClientRow.client_id == "CLI-002")
    )
    assert client_row is not None
    assert client_row.custom_attributes["account_status"] == "At Risk"
    invoice = session.scalar(
        select(InvoiceRow).where(
            InvoiceRow.workspace_id == workspace_id,
            InvoiceRow.invoice_id == "INV-00014",
        )
    )
    assert invoice is not None
    assert invoice.status == "Overdue"
    meeting = session.scalar(select(MeetingRow).where(MeetingRow.workspace_id == workspace_id).limit(1))
    assert meeting is not None
    assert meeting.starts_at is None
    assert "meeting_date" in meeting.custom_attributes


def _prepare(client, workspace: dict, payload: bytes) -> dict:
    created = _upload(client, workspace, payload)
    _confirm(client, workspace, created["job_id"], _accept(created))
    resolved = client.post(
        f"/api/v1/imports/{created['job_id']}/relationships",
        headers=_headers(workspace),
    )
    assert resolved.status_code == 200, resolved.text
    preview = client.post(
        f"/api/v1/imports/{created['job_id']}/preview",
        headers=_headers(workspace),
    )
    assert preview.status_code == 200, preview.text
    return created


def _legal_decisions(created: dict) -> list[dict]:
    decisions = []
    for sheet in created["suggestions"]:
        claimed: set[str] = set()
        chosen: dict[str, tuple[str, str | None]] = {}
        ordered = sorted(
            sheet["suggestions"],
            key=lambda item: (
                0 if item["disposition"] == "map" else 1,
                -item["confidence"],
                0 if item["source_field"] == item.get("canonical_field") else 1,
                item["source_field"],
            ),
        )
        for item in ordered:
            field = item["canonical_field"]
            disposition = item["disposition"]
            if disposition == "map" and field in claimed:
                disposition = "custom"
                field = None
            elif disposition == "map" and field:
                claimed.add(field)
            chosen[item["source_field"]] = (disposition, field)
        for item in sheet["suggestions"]:
            disposition, field = chosen[item["source_field"]]
            decisions.append(
                {
                    "sheet_name": sheet["sheet_name"],
                    "source_field": item["source_field"],
                    "disposition": disposition,
                    "canonical_field": field,
                }
            )
    return decisions


def _workspace(client, name: str) -> dict:
    response = client.post("/api/v1/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _headers(workspace: dict) -> dict[str, str]:
    return {"X-Workspace-Id": workspace["id"]}


def _upload(client, workspace: dict, payload: bytes, filename: str = "people.csv") -> dict:
    response = client.post(
        "/api/v1/imports",
        headers=_headers(workspace),
        files={"file": (filename, payload, "application/octet-stream")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _accept(created: dict) -> list[dict]:
    return _legal_decisions(created)


def _confirm(client, workspace: dict, job_id: str, decisions: list[dict]) -> dict:
    response = client.put(
        f"/api/v1/imports/{job_id}/mappings",
        headers=_headers(workspace),
        json={"decisions": decisions},
    )
    assert response.status_code == 200, response.text
    return response.json()
