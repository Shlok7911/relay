"""Upload, inspect, correct, version, and delete structured datasets."""

from uuid import uuid4

from relay.api.deps import get_embedder
from relay.models.knowledge import EMBEDDING_DIMENSIONS
from relay.structured.synthetic import build_northstar_workbook

EMPLOYEES = (
    "employee_id,employee_name,department,hire_date,currency\n"
    "E-1001,Amina Rahman,Finance,2021-03-14,AED\n"
    "E-1002,Jonas Keller,Engineering,2019-11-02,EUR\n"
    "E-1003,,Operations,not-a-date,USD\n"
    "E-1001,Lina Rahman,Finance,2021-03-14,aed\n"
    "E-1004,Priya Shah,Finance,2022-01-08,USD\n"
).encode()

SUPPLIES = b"item_code,color,qty_on_hand\nPEN-1,Teal,40\nPEN-2,Sand,12\n"

NOTES = b"notes,amount\nhello,10\nworld,20\n"


class KeywordEmbedder:
    provider = "test"
    model = "test-embedding"
    dimensions = EMBEDDING_DIMENSIONS

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, *([0.0] * (EMBEDDING_DIMENSIONS - 1))]


def test_csv_upload_profiles_schema_validation_and_preview(client):
    owner = _workspace(client, "Northstar Structured")
    created = _upload(client, owner, "employees.csv", EMPLOYEES, "text/csv")
    assert created["status"] == "failed"
    assert created["row_count"] == 5
    assert created["column_count"] == 5
    assert "workspace_id" not in created
    assert "blocking" in created["error_detail"]

    listed = client.get("/api/v1/datasets", headers=_headers(owner))
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["datasets"]] == [created["id"]]

    detail = client.get(f"/api/v1/datasets/{created['id']}", headers=_headers(owner))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["versions"][0]["version_number"] == 1
    assert body["versions"][0]["is_current"] is True
    assert "workspace_id" not in body

    tables = client.get(f"/api/v1/datasets/{created['id']}/tables", headers=_headers(owner))
    assert tables.status_code == 200, tables.text
    sheet = tables.json()["tables"][0]
    assert sheet["name"] == "employees"
    assert sheet["suggested_domain"] == "employees"

    schema = client.get(f"/api/v1/datasets/{created['id']}/schema", headers=_headers(owner))
    assert schema.status_code == 200, schema.text
    columns = {column["source_name"]: column for column in schema.json()["tables"][0]["columns"]}
    assert columns["employee_id"]["semantic_role"] == "employee_id"
    assert columns["employee_id"]["semantic_origin"] == "system"
    assert columns["employee_id"]["validation_status"] == "inferred"
    assert columns["hire_date"]["inferred_type"] == "date"
    assert columns["currency"]["min_value"] is None
    assert schema.json()["roles"]

    profile = client.get(f"/api/v1/datasets/{created['id']}/profile", headers=_headers(owner))
    assert profile.status_code == 200, profile.text
    assert profile.json()["filename"] == "employees.csv"
    assert profile.json()["tables"][0]["columns"][0]["sample_values"]

    issues = client.get(f"/api/v1/datasets/{created['id']}/issues", headers=_headers(owner))
    assert issues.status_code == 200, issues.text
    by_code = {}
    for issue in issues.json()["issues"]:
        by_code.setdefault(issue["code"], []).append(issue)
    assert by_code["invalid_date"][0]["source_value"] == "not-a-date"
    assert by_code["invalid_date"][0]["severity"] == "error"
    assert by_code["missing_required"][0]["column_name"] == "employee_name"
    assert by_code["duplicate_record"][0]["severity"] == "error"
    assert any(issue["code"] == "inconsistent_currency" for issue in issues.json()["issues"])

    preview = client.get(
        f"/api/v1/datasets/{created['id']}/records",
        headers=_headers(owner),
        params={"limit": 2, "offset": 1},
    )
    assert preview.status_code == 200, preview.text
    page = preview.json()
    assert page["total"] == 5
    assert page["limit"] == 2
    assert page["offset"] == 1
    assert page["rows"][0]["row_index"] == 1
    assert page["rows"][0]["values"][1] == "Jonas Keller"
    assert page["columns"][0] == "employee_id"
    assert "workspace_id" not in page


def test_unfamiliar_dataset_stays_unassigned_and_ready(client):
    owner = _workspace(client, "Supplies")
    created = _upload(client, owner, "supplies.csv", SUPPLIES, "text/csv")
    assert created["status"] == "ready"
    schema = client.get(f"/api/v1/datasets/{created['id']}/schema", headers=_headers(owner))
    table = schema.json()["tables"][0]
    assert table["suggested_domain"] is None
    assert all(column["semantic_role"] is None for column in table["columns"])
    assert table["columns"][2]["inferred_type"] == "integer"


def test_user_can_correct_and_clear_a_column_meaning(client):
    owner = _workspace(client, "Corrections")
    created = _upload(client, owner, "notes.csv", NOTES, "text/csv")
    assert created["status"] == "ready"
    schema = client.get(f"/api/v1/datasets/{created['id']}/schema", headers=_headers(owner)).json()
    notes = next(column for column in schema["tables"][0]["columns"] if column["source_name"] == "notes")
    unknown = client.patch(
        f"/api/v1/datasets/{created['id']}/columns/{notes['id']}",
        headers=_headers(owner),
        json={"semantic_role": "not_a_role"},
    )
    assert unknown.status_code == 400
    assert unknown.json()["detail"]["code"] == "unknown_role"
    rejected = client.patch(
        f"/api/v1/datasets/{created['id']}/columns/{notes['id']}",
        headers=_headers(owner),
        json={"semantic_role": "amount", "workspace_id": str(owner["id"])},
    )
    assert rejected.status_code == 422

    corrected = client.patch(
        f"/api/v1/datasets/{created['id']}/columns/{notes['id']}",
        headers=_headers(owner),
        json={"semantic_role": "amount"},
    )
    assert corrected.status_code == 200, corrected.text
    body = corrected.json()
    assert body["column"]["semantic_role"] == "amount"
    assert body["column"]["semantic_origin"] == "user"
    assert body["column"]["validation_status"] == "confirmed"
    assert body["status"] == "failed"
    assert body["error_count"] >= 1

    cleared = client.patch(
        f"/api/v1/datasets/{created['id']}/columns/{notes['id']}",
        headers=_headers(owner),
        json={"semantic_role": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["column"]["semantic_role"] is None
    assert cleared.json()["status"] == "ready"
    preview = client.get(f"/api/v1/datasets/{created['id']}/records", headers=_headers(owner))
    assert preview.json()["rows"][0]["values"][0] == "hello"


def test_xlsx_workbook_exposes_every_sheet(client):
    owner = _workspace(client, "Workbook")
    created = _upload(
        client,
        owner,
        "northstar.xlsx",
        build_northstar_workbook(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    tables = client.get(f"/api/v1/datasets/{created['id']}/tables", headers=_headers(owner))
    names = [table["name"] for table in tables.json()["tables"]]
    assert "Empty" in names
    assert "Office Supplies" in names
    assert len(names) == 9
    empty = next(table for table in tables.json()["tables"] if table["name"] == "Empty")
    assert empty["is_empty"] is True
    supplies = next(table for table in tables.json()["tables"] if table["name"] == "Office Supplies")
    preview = client.get(
        f"/api/v1/datasets/{created['id']}/records",
        headers=_headers(owner),
        params={"table_id": supplies["id"]},
    )
    assert preview.status_code == 200, preview.text
    assert any(value.startswith("=") for row in preview.json()["rows"] for value in row["values"])
    missing = client.get(f"/api/v1/datasets/{created['id']}/records", headers=_headers(owner))
    assert missing.status_code == 400
    assert missing.json()["detail"]["code"] == "table_required"


def test_reupload_versions_and_deletion_stay_in_the_workspace(client):
    owner = _workspace(client, "Versions")
    other = _workspace(client, "Other Versions")
    created = _upload(client, owner, "supplies.csv", SUPPLIES, "text/csv")
    second = client.post(
        f"/api/v1/datasets/{created['id']}/versions",
        headers=_headers(owner),
        files={"file": ("supplies-v2.csv", b"item_code,color\nPEN-9,Ink\n", "text/csv")},
    )
    assert second.status_code == 201, second.text
    assert second.json()["version_number"] == 2
    assert second.json()["row_count"] == 1
    detail = client.get(f"/api/v1/datasets/{created['id']}", headers=_headers(owner)).json()
    assert [version["version_number"] for version in detail["versions"]] == [2, 1]
    assert [version["is_current"] for version in detail["versions"]] == [True, False]
    first = next(version for version in detail["versions"] if version["version_number"] == 1)
    older = client.get(
        f"/api/v1/datasets/{created['id']}/records",
        headers=_headers(owner),
        params={"version_id": first["id"]},
    )
    assert older.status_code == 200, older.text
    assert older.json()["total"] == 2
    assert older.json()["rows"][0]["values"][0] == "PEN-1"

    hidden = client.get(f"/api/v1/datasets/{created['id']}", headers=_headers(other))
    assert hidden.status_code == 404
    assert hidden.json()["detail"]["code"] == "dataset_not_found"
    assert client.get("/api/v1/datasets", headers=_headers(other)).json()["datasets"] == []
    denied = client.delete(f"/api/v1/datasets/{created['id']}", headers=_headers(other))
    assert denied.status_code == 404
    removed = client.delete(f"/api/v1/datasets/{created['id']}", headers=_headers(owner))
    assert removed.status_code == 204, removed.text
    assert client.get("/api/v1/datasets", headers=_headers(owner)).json()["datasets"] == []
    gone = client.get(
        f"/api/v1/datasets/{created['id']}/records",
        headers=_headers(owner),
        params={"version_id": first["id"]},
    )
    assert gone.status_code == 404


def test_deletion_does_not_remove_knowledge_documents(client):
    owner = _workspace(client, "Keep Documents")
    client.app.dependency_overrides[get_embedder] = lambda: KeywordEmbedder()
    document = client.post(
        "/api/v1/documents",
        headers=_headers(owner),
        files={"file": ("policy.txt", b"Expense reports are due in 30 days.\n", "text/plain")},
    )
    assert document.status_code == 201, document.text
    created = _upload(client, owner, "supplies.csv", SUPPLIES, "text/csv")
    removed = client.delete(f"/api/v1/datasets/{created['id']}", headers=_headers(owner))
    assert removed.status_code == 204, removed.text
    still = client.get(f"/api/v1/documents/{document.json()['id']}", headers=_headers(owner))
    assert still.status_code == 200, still.text
    assert still.json()["filename"] == "policy.txt"


def test_malformed_and_rejected_uploads(client):
    owner = _workspace(client, "Malformed")
    broken = _upload(client, owner, "broken.xlsx", b"not-a-workbook", "application/octet-stream")
    assert broken["status"] == "failed"
    assert "could not be opened" in broken["error_detail"]
    issues = client.get(f"/api/v1/datasets/{broken['id']}/issues", headers=_headers(owner))
    assert issues.json()["issues"][0]["code"] == "malformed_file"
    assert client.get(f"/api/v1/datasets/{broken['id']}/tables", headers=_headers(owner)).json()["tables"] == []

    binary = _upload(client, owner, "broken.csv", b"\xff\xfe\x00", "text/csv")
    assert binary["status"] == "failed"

    rejected = client.post(
        "/api/v1/datasets",
        headers=_headers(owner),
        files={"file": ("staff.csv.xlsx", b"a,b\n1,2\n", "text/csv")},
    )
    assert rejected.status_code == 400
    assert rejected.json()["detail"]["code"] == "double_extension"
    empty = client.post(
        "/api/v1/datasets",
        headers=_headers(owner),
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert empty.status_code == 400
    assert empty.json()["detail"]["code"] == "empty_file"
    macro = client.post(
        "/api/v1/datasets",
        headers=_headers(owner),
        files={"file": ("book.xlsm", b"PK", "application/octet-stream")},
    )
    assert macro.status_code == 400
    listed = client.get("/api/v1/datasets", headers=_headers(owner)).json()["datasets"]
    assert {item["filename"] for item in listed} == {"broken.xlsx", "broken.csv"}


def test_pagination_on_a_large_csv(client):
    owner = _workspace(client, "Large")
    rows = "".join(f"E-{index},Person {index}\n" for index in range(3000))
    payload = f"employee_id,employee_name\n{rows}".encode()
    created = _upload(client, owner, "staff.csv", payload, "text/csv")
    assert created["status"] == "ready"
    assert created["row_count"] == 3000
    page = client.get(
        f"/api/v1/datasets/{created['id']}/records",
        headers=_headers(owner),
        params={"limit": 50, "offset": 2950},
    )
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["total"] == 3000
    assert len(body["rows"]) == 50
    assert body["rows"][0]["row_index"] == 2950
    assert body["rows"][-1]["values"] == ["E-2999", "Person 2999"]
    tail = client.get(
        f"/api/v1/datasets/{created['id']}/records",
        headers=_headers(owner),
        params={"limit": 50, "offset": 3000},
    )
    assert tail.json()["rows"] == []
    assert tail.json()["total"] == 3000


def test_missing_dataset_uses_the_workspace_scope(client):
    owner = _workspace(client, "Missing")
    missing = client.get(f"/api/v1/datasets/{uuid4()}", headers=_headers(owner))
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "dataset_not_found"


def _upload(client, workspace: dict, filename: str, payload: bytes, content_type: str) -> dict:
    response = client.post(
        "/api/v1/datasets",
        headers=_headers(workspace),
        files={"file": (filename, payload, content_type)},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _workspace(client, name: str) -> dict:
    response = client.post("/api/v1/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _headers(workspace: dict) -> dict[str, str]:
    return {"X-Workspace-Id": workspace["id"]}
