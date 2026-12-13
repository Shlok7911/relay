"""Detection-aware resolution, N:M specs, and omitted optional references."""

from io import BytesIO
from uuid import UUID

from openpyxl import Workbook
from sqlalchemy import func, select

from relay.models import (
    ImportRelationshipDefinition,
    RelationshipLink,
    RelationshipResolution,
)
from relay.models.enums import RelationshipDefinitionRole, RelationshipDefinitionStatus

PEOPLE = b"employee_id,manager_id,job_level\nE1,,L1\nE2,E1,L4\n"
COUNTS = (
    "resolved_count",
    "missing_count",
    "ambiguous_count",
    "empty_count",
    "target_absent_count",
    "blocking_issue_count",
    "warning_count",
    "dependency_order",
)


def test_trusted_detection_matches_a_job_that_never_detected(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    detected_job = _confirmed_csv(client, owner, PEOPLE)
    plain_job = _confirmed_csv(client, owner, PEOPLE)
    detected = client.post(_definitions(detected_job) + "/detect", headers=_headers(owner), json={})
    assert detected.status_code == 200, detected.text
    assert detected.json()["detected"] is True
    assert all(item["status"] == "trusted" for item in detected.json()["definitions"])

    with_detection = client.post(f"/api/v1/imports/{detected_job}/relationships", headers=_headers(owner))
    without_detection = client.post(f"/api/v1/imports/{plain_job}/relationships", headers=_headers(owner))

    assert with_detection.status_code == 200, with_detection.text
    assert without_detection.status_code == 200, without_detection.text
    assert {key: with_detection.json()[key] for key in COUNTS} == {
        key: without_detection.json()[key] for key in COUNTS
    }
    assert _field_counts(session, detected_job) == _field_counts(session, plain_job)


def test_many_to_many_gate_resolves_approved_legs_once(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    detected_job = _confirmed_book(client, owner)
    plain_job = _confirmed_book(client, owner)
    client.post(_definitions(detected_job) + "/detect", headers=_headers(owner), json={})
    listed = _list(client, owner, detected_job)
    claim = _fk(listed, "approval", "expense_claim_id")
    approver = _fk(listed, "approval", "approver_employee_id")
    first = client.post(f"/api/v1/imports/{detected_job}/relationships", headers=_headers(owner))
    assert first.status_code == 200, first.text
    plain = client.post(f"/api/v1/imports/{plain_job}/relationships", headers=_headers(owner))
    assert plain.status_code == 200, plain.text
    session.expire_all()
    snapshot_id = session.scalar(
        select(RelationshipResolution.id).where(RelationshipResolution.job_id == UUID(detected_job))
    )

    parent = client.post(
        _definitions(detected_job),
        headers=_headers(owner),
        json=_many("expense_claim", "employee"),
    )
    assert parent.status_code == 200, parent.text
    assert parent.json()["status"] == "suggested"
    blocked = client.post(f"/api/v1/imports/{detected_job}/relationships", headers=_headers(owner))
    session.expire_all()

    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["code"] == "relationships_need_review"
    assert session.scalar(select(func.count()).select_from(RelationshipResolution).where(
        RelationshipResolution.job_id == UUID(detected_job)
    )) == 0
    assert _field_counts(session, detected_job) == {}
    assert snapshot_id is not None

    approved = client.patch(
        _definitions(detected_job, parent.json()["id"]),
        headers=_headers(owner),
        json={"status": "approved"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    resolved = client.post(f"/api/v1/imports/{detected_job}/relationships", headers=_headers(owner))
    assert resolved.status_code == 200, resolved.text
    session.expire_all()
    detected_counts = _field_counts(session, detected_job)
    plain_counts = _field_counts(session, plain_job)
    assert detected_counts[("approval", "expense_claim_id")] == plain_counts[("approval", "expense_claim_id")] == 1
    assert detected_counts[("approval", "approver_employee_id")] == plain_counts[("approval", "approver_employee_id")] == 1
    kept = session.scalar(
        select(RelationshipResolution.id).where(RelationshipResolution.job_id == UUID(detected_job))
    )
    stored_parent = session.get(ImportRelationshipDefinition, UUID(parent.json()["id"]))
    assert stored_parent is not None
    stored_parent.status = RelationshipDefinitionStatus.SUGGESTED
    stored_parent.confirmed_by = None
    stored_parent.review_required = True
    session.commit()

    retained = client.post(f"/api/v1/imports/{detected_job}/relationships", headers=_headers(owner))
    session.expire_all()
    assert retained.status_code == 409, retained.text
    assert retained.json()["detail"]["code"] == "relationships_need_review"
    assert session.scalar(
        select(RelationshipResolution.id).where(RelationshipResolution.job_id == UUID(detected_job))
    ) == kept
    assert _field_counts(session, detected_job) == detected_counts
    assert session.get(ImportRelationshipDefinition, UUID(claim["id"])).role.value == "junction_fk"
    assert session.get(ImportRelationshipDefinition, UUID(approver["id"])).role.value == "junction_fk"

    removed = client.delete(_definitions(detected_job, parent.json()["id"]), headers=_headers(owner))
    assert removed.status_code == 204, removed.text
    restored = client.post(f"/api/v1/imports/{detected_job}/relationships", headers=_headers(owner))
    assert restored.status_code == 200, restored.text
    session.expire_all()
    assert session.scalar(
        select(func.count()).select_from(ImportRelationshipDefinition).where(
            ImportRelationshipDefinition.job_id == UUID(detected_job),
            ImportRelationshipDefinition.role == RelationshipDefinitionRole.MANY_TO_MANY,
        )
    ) == 0
    assert _field_counts(session, detected_job)[("approval", "expense_claim_id")] == 1
    assert _field_counts(session, detected_job)[("approval", "approver_employee_id")] == 1
    assert session.get(ImportRelationshipDefinition, UUID(claim["id"])).role.value == "direct"
    assert session.get(ImportRelationshipDefinition, UUID(approver["id"])).role.value == "direct"


def test_rejected_required_relationship_blocks_resolution(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    job_id = _confirmed_book(client, owner)
    client.post(_definitions(job_id) + "/detect", headers=_headers(owner), json={})
    edge = _fk(_list(client, owner, job_id), "hr_request", "employee_id")
    removed = client.delete(_definitions(job_id, edge["id"]), headers=_headers(owner))
    assert removed.status_code == 200, removed.text
    assert removed.json()["status"] == "rejected"

    blocked = client.post(f"/api/v1/imports/{job_id}/relationships", headers=_headers(owner))
    session.expire_all()

    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["code"] == "relationship_invalid"
    assert session.scalar(
        select(func.count()).select_from(RelationshipResolution).where(RelationshipResolution.job_id == UUID(job_id))
    ) == 0


def test_rejected_optional_manager_is_omitted_and_other_blockers_still_refuse_commit(client, session, temp_dir):
    owner = _workspace(client, "Acme")
    job_id = _confirmed_book(client, owner, _blocking_book())
    client.post(_definitions(job_id) + "/detect", headers=_headers(owner), json={})
    manager = _fk(_list(client, owner, job_id), "employee", "manager_id")
    removed = client.delete(_definitions(job_id, manager["id"]), headers=_headers(owner))
    assert removed.status_code == 200, removed.text
    assert removed.json()["status"] == "rejected"
    assert removed.json()["validation"]["valid"] is True

    resolved = client.post(f"/api/v1/imports/{job_id}/relationships", headers=_headers(owner))
    assert resolved.status_code == 200, resolved.text
    session.expire_all()
    assert ("employee", "manager_id") not in _field_counts(session, job_id)
    preview = client.post(f"/api/v1/imports/{job_id}/preview", headers=_headers(owner))
    assert preview.status_code == 200, preview.text
    page = client.get(f"/api/v1/imports/{job_id}/preview", headers=_headers(owner))
    issues = client.get(f"/api/v1/imports/{job_id}/issues", headers=_headers(owner))
    codes = {issue["code"] for issue in issues.json()["issues"]}

    assert page.status_code == 200, page.text
    manager_values = [
        field["value"]
        for row in page.json()["rows"]
        for field in row["fields"]
        if field["name"] == "manager_id"
    ]
    assert manager_values
    assert set(manager_values) == {None}
    assert "relationship_omitted" in codes
    assert "resolution_link_missing" not in codes
    assert any(issue["blocks_commit"] for issue in issues.json()["issues"])
    commit = client.post(f"/api/v1/imports/{job_id}/commit", headers=_headers(owner))
    assert commit.status_code == 409, commit.text
    assert commit.json()["detail"]["code"] == "preview_blocked"


def test_missing_reference_without_detection_keeps_the_legacy_preview(client, temp_dir):
    owner = _workspace(client, "Acme")
    job_id = _confirmed_csv(client, owner, b"employee_id,manager_id\nE1,E9\n")
    resolved = client.post(f"/api/v1/imports/{job_id}/relationships", headers=_headers(owner))
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["missing_count"] == 1
    preview = client.post(f"/api/v1/imports/{job_id}/preview", headers=_headers(owner))
    assert preview.status_code == 200, preview.text
    page = client.get(f"/api/v1/imports/{job_id}/preview", headers=_headers(owner))
    issues = client.get(f"/api/v1/imports/{job_id}/issues", headers=_headers(owner))

    stored = issues.json()["issues"]
    codes = {issue["code"] for issue in stored}
    missing = next(issue for issue in stored if issue["code"] == "missing_reference")
    manager = next(
        field
        for row in page.json()["rows"]
        for field in row["fields"]
        if field["name"] == "manager_id"
    )
    assert manager["value"] is None
    assert missing["severity"] == "warning"
    assert missing["blocks_commit"] is False
    assert "relationship_omitted" not in codes
    assert "resolution_link_missing" not in codes


def _field_counts(session, job_id: str) -> dict[tuple[str, str], int]:
    rows = session.execute(
        select(RelationshipLink.source_entity, RelationshipLink.canonical_field, func.count())
        .join(RelationshipResolution, RelationshipLink.resolution_id == RelationshipResolution.id)
        .where(RelationshipResolution.job_id == UUID(job_id))
        .group_by(RelationshipLink.source_entity, RelationshipLink.canonical_field)
    ).all()
    return {(entity, field): count for entity, field, count in rows}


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


def _definitions(job_id: str, definition_id: str | None = None) -> str:
    path = f"/api/v1/imports/{job_id}/relationship-definitions"
    if definition_id is None:
        return path
    return f"{path}/{definition_id}"


def _list(client, owner: dict, job_id: str) -> dict:
    response = client.get(_definitions(job_id), headers=_headers(owner))
    assert response.status_code == 200, response.text
    return response.json()


def _fk(body: dict, entity: str, field: str) -> dict:
    for item in body["definitions"]:
        if item["fk_entity"] == entity and item["fk_field"] == field:
            return item
    raise AssertionError(f"missing {entity}.{field}")


def _confirmed_csv(client, owner: dict, payload: bytes) -> str:
    created = _upload(client, owner, payload, "people.csv", "text/csv")
    _confirm(client, owner, created["job_id"], _accept(created))
    return created["job_id"]


def _confirmed_book(client, owner: dict, payload: bytes | None = None) -> str:
    created = _upload(
        client,
        owner,
        payload or _operations_book(),
        "operations.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    _confirm(client, owner, created["job_id"], _accept(created))
    return created["job_id"]


def _operations_book() -> bytes:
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
    return _save(book)


def _blocking_book() -> bytes:
    book = Workbook()
    people = book.active
    people.title = "Employees"
    people.append(["employee_id", "manager_id"])
    people.append(["E1", "E9"])
    requests = book.create_sheet("HR Requests")
    requests.append(["hr_request_id", "employee_id"])
    requests.append(["R1", None])
    return _save(book)


def _save(book: Workbook) -> bytes:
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


def _upload(client, workspace: dict, payload: bytes, filename: str, content_type: str):
    response = client.post(
        "/api/v1/imports",
        headers=_headers(workspace),
        files={"file": (filename, payload, content_type)},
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
