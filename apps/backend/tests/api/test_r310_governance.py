"""R3.10 workspace reporting currency and headcount planner-path parity."""

from relay.api.deps import get_structured_query_planner
from relay.structured.query.plan import AggregationSpec, PlannerDecision, StructuredQueryPlan, TableRef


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


def test_reporting_currency_is_workspace_scoped(client):
    owner = _workspace(client, "R310 FX Owner")
    other = _workspace(client, "R310 FX Other")
    rejected = client.put(
        "/api/v1/datasets/reporting-currency",
        headers=_headers(owner),
        json={"currency_code": "XXX"},
    )
    assert rejected.status_code == 400, rejected.text
    configured = client.put(
        "/api/v1/datasets/reporting-currency",
        headers=_headers(owner),
        json={"currency_code": "USD"},
    )
    assert configured.status_code == 200, configured.text
    assert configured.json()["currency_code"] == "USD"
    other_view = client.get("/api/v1/datasets/reporting-currency", headers=_headers(other))
    assert other_view.json()["status"] == "unconfigured"
    cleared = client.put(
        "/api/v1/datasets/reporting-currency",
        headers=_headers(owner),
        json={"currency_code": None},
    )
    assert cleared.json()["status"] == "unconfigured"


def test_headcount_llm_planner_override_still_uses_workspace_default(client):
    owner = _workspace(client, "R310 Headcount Planner")
    directory = _upload(client, owner, "employee_directory.csv", DIRECTORY)
    reference = _upload(client, owner, "employee_reference.csv", REFERENCE)
    client.put(
        "/api/v1/datasets/headcount-source",
        headers=_headers(owner),
        json={"dataset_id": directory["id"]},
    )

    class _Planner:
        def plan(self, question, catalog, date_order=None):
            table = next(item for item in catalog.tables if item.dataset_name == "employee_reference")
            return PlannerDecision(
                status="plan",
                interpreted_intent="wrong roster",
                plan=StructuredQueryPlan(
                    interpreted_intent="count",
                    source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
                    aggregations=[AggregationSpec(function="count", table_id=table.id, alias="record_count")],
                ),
            )

    client.app.dependency_overrides[get_structured_query_planner] = lambda: _Planner()
    try:
        answered = client.post(
            "/api/v1/datasets/query",
            headers=_headers(owner),
            json={"question": "What's our total headcount?"},
        )
        body = answered.json()
        assert body["status"] == "answered", body
        assert body["matched_record_count"] == 3
        assert body["datasets_used"][0]["dataset_id"] == directory["id"]
        explicit = client.post(
            "/api/v1/datasets/query",
            headers=_headers(owner),
            json={"question": "How many employees are in employee_reference?"},
        )
        assert explicit.json()["matched_record_count"] == 2
        assert explicit.json()["datasets_used"][0]["dataset_id"] == reference["id"]
    finally:
        client.app.dependency_overrides.pop(get_structured_query_planner, None)
