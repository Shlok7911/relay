"""R3.9 API: headcount config, currency metadata, correction audit."""

from sqlalchemy import select

from relay.models.structured import StructuredColumn, StructuredColumnCorrection
from relay.structured.governance import correct_project_start_date

DIRECTORY = (
    "employee_id,first_name,department,joining_date\n"
    "E-1,Ada,Engineering,2021-01-01\n"
    "E-2,Ben,Engineering,2022-01-01\n"
    "E-3,Cid,Sales,2023-01-01\n"
).encode()
REFERENCE = (
    "employee_ref,department,status\n"
    "R-1,Engineering,Active\n"
    "R-2,Sales,Active\n"
).encode()
PROJECTS = (
    "project_id,project_name,start_date,actual_expenditure\n"
    "P-1,Atlas,2023-02-01,100\n"
    "P-2,Billing,2023-04-01,200\n"
).encode()
BUDGETS = (
    "fiscal_year,fiscal_quarter,department,quarterly_allocation\n"
    "2024,Q1,Engineering,1000\n"
    "2024,Q1,Sales,500\n"
).encode()


def _workspace(client, name):
    created = client.post("/api/v1/workspaces", json={"name": name})
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _headers(workspace_id):
    return {"X-Workspace-Id": str(workspace_id)}


def _upload(client, workspace_id, filename, payload):
    response = client.post(
        "/api/v1/datasets",
        headers=_headers(workspace_id),
        files={"file": (filename, payload, "text/csv")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _seed(client, workspace_id):
    directory = _upload(client, workspace_id, "employee_directory.csv", DIRECTORY)
    reference = _upload(client, workspace_id, "employee_reference.csv", REFERENCE)
    projects = _upload(client, workspace_id, "project_register.csv", PROJECTS)
    budgets = _upload(client, workspace_id, "department_budgets_quarterly.csv", BUDGETS)
    assert directory["status"] == reference["status"] == projects["status"] == budgets["status"] == "ready"
    return directory, reference, projects, budgets


def test_headcount_configuration_validation_and_use(client):
    owner = _workspace(client, "R39 Headcount")
    other = _workspace(client, "R39 Other")
    directory, reference, projects, _budgets = _seed(client, owner)
    foreign = _upload(client, other, "employee_directory.csv", DIRECTORY)

    # Cross-workspace dataset cannot be selected.
    rejected = client.put(
        "/api/v1/datasets/headcount-source", headers=_headers(owner), json={"dataset_id": foreign["id"]}
    )
    assert rejected.status_code == 404, rejected.text

    # Incompatible (project) dataset is rejected.
    incompatible = client.put(
        "/api/v1/datasets/headcount-source", headers=_headers(owner), json={"dataset_id": projects["id"]}
    )
    assert incompatible.status_code == 400, incompatible.text
    assert incompatible.json()["detail"]["code"] == "headcount_dataset_incompatible"

    # No config -> clarification with both rosters.
    unconfigured = client.post(
        "/api/v1/datasets/query", headers=_headers(owner), json={"question": "How many employees are in the company?"}
    )
    assert unconfigured.status_code == 200, unconfigured.text
    assert unconfigured.json()["status"] == "clarification_needed"

    configured = client.put(
        "/api/v1/datasets/headcount-source", headers=_headers(owner), json={"dataset_id": directory["id"]}
    )
    assert configured.status_code == 200, configured.text
    assert configured.json()["status"] == "configured"
    assert configured.json()["dataset_id"] == directory["id"]

    answered = client.post(
        "/api/v1/datasets/query", headers=_headers(owner), json={"question": "How many employees do we have?"}
    )
    body = answered.json()
    assert body["status"] == "answered", body
    assert body["matched_record_count"] == 3  # independent count of DIRECTORY rows
    assert "employee directory" in body["answer"]
    assert body["datasets_used"][0]["dataset_id"] == directory["id"]
    assert body["datasets_used"][0]["version_number"] == 1

    # Explicit request overrides the default.
    explicit = client.post(
        "/api/v1/datasets/query", headers=_headers(owner),
        json={"question": "How many employees are in employee_reference?"},
    )
    explicit_body = explicit.json()
    assert explicit_body["status"] == "answered", explicit_body
    assert explicit_body["matched_record_count"] == 2
    assert explicit_body["datasets_used"][0]["dataset_id"] == reference["id"]

    # Workspace B cannot read workspace A's configuration effect via its own endpoint.
    other_view = client.get("/api/v1/datasets/headcount-source", headers=_headers(other))
    assert other_view.json()["status"] == "unconfigured"


def test_configured_dataset_deleted_is_explicit_never_silent(client):
    owner = _workspace(client, "R39 Deleted")
    directory, _reference, _projects, _budgets = _seed(client, owner)
    client.put(
        "/api/v1/datasets/headcount-source", headers=_headers(owner), json={"dataset_id": directory["id"]}
    )
    deleted = client.delete(f"/api/v1/datasets/{directory['id']}", headers=_headers(owner))
    assert deleted.status_code == 204, deleted.text
    view = client.get("/api/v1/datasets/headcount-source", headers=_headers(owner))
    assert view.json()["status"] == "unavailable"
    answered = client.post(
        "/api/v1/datasets/query", headers=_headers(owner), json={"question": "How many employees do we have?"}
    )
    body = answered.json()
    assert body["status"] == "clarification_needed", body
    assert "no other employee dataset was substituted" in body["answer"].lower()


def test_currency_metadata_provenance(client):
    owner = _workspace(client, "R39 Currency")
    other = _workspace(client, "R39 Currency Other")
    _d, _r, _p, budgets = _seed(client, owner)

    view = client.get(f"/api/v1/datasets/{budgets['id']}/currency-metadata", headers=_headers(owner))
    assert view.json()["status"] == "not_recorded"
    assert view.json()["currency_code"] is None

    foreign = client.get(f"/api/v1/datasets/{budgets['id']}/currency-metadata", headers=_headers(other))
    assert foreign.status_code == 404, foreign.text

    bad = client.put(
        f"/api/v1/datasets/{budgets['id']}/currency-metadata", headers=_headers(owner),
        json={"currency_code": "XXX", "source_reference": "Finance memo"},
    )
    assert bad.status_code == 400, bad.text

    saved = client.put(
        f"/api/v1/datasets/{budgets['id']}/currency-metadata", headers=_headers(owner),
        json={"currency_code": "USD", "source_reference": "Finance admin confirmation 2026-12-14", "supplied_by": "finance_admin"},
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["status"] == "known"
    assert body["currency_code"] == "USD"
    assert body["provenance_type"] == "manual_admin"
    assert body["supplied_by"] == "finance_admin"


def test_project_start_date_correction_is_audited_and_idempotent(client, session):
    owner = _workspace(client, "R39 Correction")
    _d, _r, projects, _b = _seed(client, owner)
    column = session.scalar(
        select(StructuredColumn).where(
            StructuredColumn.workspace_id == owner, StructuredColumn.source_name == "start_date"
        )
    )
    assert column is not None
    # Future ingestion already classifies correctly for a project_register sheet.
    assert column.semantic_role == "project_start_date"
    # Simulate the R3.8 stored state, then apply the auditable correction.
    column.semantic_role = "hire_date"
    column.semantic_origin = "system"
    column.validation_status = "inferred"
    session.commit()

    result = correct_project_start_date(session, owner)
    session.commit()
    assert result["status"] == "corrected"
    assert result["dataset_id"] == projects["id"]
    audits = list(session.scalars(
        select(StructuredColumnCorrection).where(StructuredColumnCorrection.column_id == column.id)
    ).all())
    assert len(audits) == 1
    assert audits[0].original_role == "hire_date"
    assert audits[0].corrected_role == "project_start_date"
    assert audits[0].provenance == "r39_data_correction"
    assert session.get(StructuredColumn, column.id).semantic_role == "project_start_date"

    again = correct_project_start_date(session, owner)
    session.commit()
    assert again["status"] == "already_correct"
    assert len(list(session.scalars(
        select(StructuredColumnCorrection).where(StructuredColumnCorrection.column_id == column.id)
    ).all())) == 1
