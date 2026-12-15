"""HTTP API integration tests for R3.2 structured queries and RAG regression."""

from datetime import date
from uuid import uuid4

from relay.api.deps import (
    get_answer_model,
    get_embedder,
    get_structured_query_explainer,
    get_structured_query_planner,
)
from relay.knowledge.grounding import DraftAnswer
from relay.models.knowledge import EMBEDDING_DIMENSIONS
from relay.structured.errors import StructuredError
from relay.structured.query.catalog import WorkspaceCatalog
from relay.structured.query.plan import (
    AggregationSpec,
    ColumnSelection,
    DateOrder,
    DateRangeFilter,
    FilterCondition,
    FilterGroup,
    PlannerDecision,
    SortSpec,
    StructuredQueryPlan,
    TableRef,
)


class _ScriptedPlanner:
    def __init__(self, handler) -> None:
        self._handler = handler

    def plan(self, question: str, catalog: WorkspaceCatalog, *, date_order: DateOrder | None = None) -> PlannerDecision:
        return self._handler(question, catalog, date_order)


class _ScriptedExplainer:
    def __init__(self, text: str) -> None:
        self._text = text

    def explain(self, question: str, result_summary: dict) -> str:
        return self._text


class _KeywordEmbedder:
    provider = "test"
    model = "test-embedding"
    dimensions = EMBEDDING_DIMENSIONS

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, *([0.0] * (EMBEDDING_DIMENSIONS - 1))]


class _ScriptedRagModel:
    def complete(self, question: str, evidence):
        return DraftAnswer(
            sufficient=True,
            answer="Expense reports are due within 30 days. [1]",
            used_evidence=(1,),
        )


def _workspace(client, name: str) -> dict:
    resp = client.post("/api/v1/workspaces", json={"name": name})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _headers(ws: dict) -> dict[str, str]:
    return {"X-Workspace-Id": ws["id"]}


def _upload_csv(client, ws: dict, filename: str, content: str) -> dict:
    resp = client.post(
        "/api/v1/datasets",
        headers=_headers(ws),
        files={"file": (filename, content.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _col(table, name: str):
    return next(col for col in table.columns if col.source_name == name)


def test_structured_query_api_end_to_end_auditability_and_catalog(client):
    ws = _workspace(client, "Structured API")
    _upload_csv(
        client,
        ws,
        "expenses.csv",
        (
            "expense_id,department,expense_date,amount,currency\n"
            "E-1,Engineering,2025-10-10,1200,QAR\n"
            "E-2,Engineering,2025-11-15,800,QAR\n"
            "E-3,Finance,2025-12-01,500,QAR\n"
            "E-4,Finance,2026-01-05,900,QAR\n"
        ),
    )

    catalog_resp = client.get("/api/v1/datasets/catalog", headers=_headers(ws))
    assert catalog_resp.status_code == 200, catalog_resp.text
    cat_body = catalog_resp.json()
    assert cat_body["dataset_counts"]["queryable"] == 1
    assert cat_body["queryable_table_count"] == 1

    def make_plan(_q, catalog: WorkspaceCatalog, _date_order):
        table = catalog.tables[0]
        return PlannerDecision(
            status="plan",
            interpreted_intent="Total QAR expenditure by department in Q4 2025",
            plan=StructuredQueryPlan(
                interpreted_intent="Total QAR expenditure by department in Q4 2025",
                source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
                select=[ColumnSelection(table_id=table.id, column_id=_col(table, "department").id, alias="department")],
                aggregations=[
                    AggregationSpec(
                        function="sum",
                        table_id=table.id,
                        column_id=_col(table, "amount").id,
                        alias="total_qar",
                    )
                ],
                filters=FilterGroup(
                    logic="and",
                    conditions=[
                        FilterCondition(table_id=table.id, column_id=_col(table, "currency").id, operator="eq", value="QAR")
                    ],
                ),
                date_ranges=[
                    DateRangeFilter(
                        table_id=table.id,
                        column_id=_col(table, "expense_date").id,
                        start=date(2025, 10, 1),
                        end=date(2025, 12, 31),
                    )
                ],
                group_by=[ColumnSelection(table_id=table.id, column_id=_col(table, "department").id, alias="department")],
                sort=[SortSpec(target="total_qar", direction="desc")],
                limit=50,
            ),
        )

    client.app.dependency_overrides[get_structured_query_planner] = lambda: _ScriptedPlanner(make_plan)
    client.app.dependency_overrides[get_structured_query_explainer] = lambda: _ScriptedExplainer(
        "Engineering spent QAR 2,000 and Finance spent QAR 500 in Q4 2025."
    )

    resp = client.post(
        "/api/v1/datasets/query",
        headers=_headers(ws),
        json={"question": "Show Q4 2025 QAR expenditure by department"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "answered"
    assert "workspace_id" not in body
    assert body["answer"] == "Engineering spent QAR 2,000 and Finance spent QAR 500 in Q4 2025."
    assert body["rows"] == [
        {"department": "Engineering", "total_qar": 2000},
        {"department": "Finance", "total_qar": 500},
    ]
    assert body["row_count"] == 2
    assert body["matched_record_count"] == 3
    assert body["total_row_count"] == 2
    assert len(body["datasets_used"]) == 1
    assert body["datasets_used"][0]["version_number"] == 1
    assert len(body["columns_used"]) >= 3
    assert len(body["applied_filters"]) == 2
    assert len(body["aggregations"]) == 1
    assert body["execution"]["read_only"] is True
    assert body["exclusions"]["total_excluded"] == 0


def test_empty_workspace_and_failed_dataset_statuses_are_distinguished(client):
    ws_empty = _workspace(client, "No Datasets Yet")
    missing_resp = client.post(
        "/api/v1/datasets/query",
        headers=_headers(ws_empty),
        json={"question": "What is our total spend?"},
    )
    assert missing_resp.status_code == 200, missing_resp.text
    assert missing_resp.json()["status"] == "no_data"
    assert "No structured datasets have been uploaded" in missing_resp.json()["answer"]

    ws_failed = _workspace(client, "Only Failed")
    ds = _upload_csv(client, ws_failed, "clean.csv", "item_code,qty\nA,1\n")
    assert ds["status"] == "ready"
    # Upload failing v2 -> must NOT silently fall back to v1
    v2 = client.post(
        f"/api/v1/datasets/{ds['id']}/versions",
        headers=_headers(ws_failed),
        files={"file": ("broken_v2.csv", b"employee_id,employee_name,hire_date\nE-1,,not-a-date\n", "text/csv")},
    )
    assert v2.status_code == 201
    assert v2.json()["status"] == "failed"

    failed_resp = client.post(
        "/api/v1/datasets/query",
        headers=_headers(ws_failed),
        json={"question": "How many items?"},
    )
    assert failed_resp.status_code == 200, failed_resp.text
    body = failed_resp.json()
    assert body["status"] == "no_data"
    assert "does not silently fall back" in body["answer"]
    assert body["dataset_statuses"][0]["availability"] == "failed"
    assert body["dataset_statuses"][0]["version_number"] == 2


def test_ambiguous_question_mixed_currencies_missing_fields_and_no_results(client):
    ws = _workspace(client, "Ambiguity And Edge Cases")
    _upload_csv(
        client,
        ws,
        "expenses.csv",
        (
            "expense_id,department,expense_date,amount,currency\n"
            "E-1,Engineering,2025-10-10,1200,QAR\n"
            "E-2,Finance,2025-11-15,500,EUR\n"
        ),
    )

    # 1. Planner asks for clarification
    client.app.dependency_overrides[get_structured_query_planner] = lambda: _ScriptedPlanner(
        lambda _q, _cat, _do: PlannerDecision(
            status="clarification",
            interpreted_intent="Total expenditure",
            clarification_question="Which currency should be used for total expenditure?",
            clarification_options=["QAR", "EUR", "Group by currency"],
        )
    )
    clarify = client.post("/api/v1/datasets/query", headers=_headers(ws), json={"question": "Total expenditure?"})
    assert clarify.status_code == 200
    assert clarify.json()["status"] == "clarification_needed"
    assert clarify.json()["clarification_options"] == ["QAR", "EUR", "Group by currency"]

    # 2. Even if planner omits currency grouping/filter on mixed-currency data, backend guard catches it!
    def unsafe_mixed_plan(_q, catalog: WorkspaceCatalog, _do):
        table = catalog.tables[0]
        return PlannerDecision(
            status="plan",
            interpreted_intent="Sum all amounts",
            plan=StructuredQueryPlan(
                interpreted_intent="Sum all amounts",
                source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
                aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=_col(table, "amount").id, alias="total")],
            ),
        )

    client.app.dependency_overrides[get_structured_query_planner] = lambda: _ScriptedPlanner(unsafe_mixed_plan)
    mixed = client.post("/api/v1/datasets/query", headers=_headers(ws), json={"question": "Sum all amounts"})
    assert mixed.status_code == 200
    assert mixed.json()["status"] == "clarification_needed"
    assert "multiple currencies" in mixed.json()["answer"]
    assert mixed.json()["rows"] == []

    # 3. Planner returns unsupported for missing semantic metric
    client.app.dependency_overrides[get_structured_query_planner] = lambda: _ScriptedPlanner(
        lambda _q, _cat, _do: PlannerDecision(
            status="unsupported",
            reason="No customer churn column exists in the uploaded datasets.",
        )
    )
    unsupported = client.post("/api/v1/datasets/query", headers=_headers(ws), json={"question": "What is our churn rate?"})
    assert unsupported.status_code == 200
    assert unsupported.json()["status"] == "unsupported"
    assert "churn" in unsupported.json()["answer"]

    # 4. Valid query with zero matching rows
    def zero_match_plan(_q, catalog: WorkspaceCatalog, _do):
        table = catalog.tables[0]
        return PlannerDecision(
            status="plan",
            interpreted_intent="Legal department expenses",
            plan=StructuredQueryPlan(
                interpreted_intent="Legal department expenses",
                source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
                select=[ColumnSelection(table_id=table.id, column_id=_col(table, "expense_id").id, alias="expense_id")],
                filters=FilterGroup(
                    logic="and",
                    conditions=[
                        FilterCondition(table_id=table.id, column_id=_col(table, "department").id, operator="eq", value="Legal")
                    ],
                ),
            ),
        )

    client.app.dependency_overrides[get_structured_query_planner] = lambda: _ScriptedPlanner(zero_match_plan)
    empty = client.post("/api/v1/datasets/query", headers=_headers(ws), json={"question": "Show Legal expenses"})
    assert empty.status_code == 200
    assert empty.json()["status"] == "answered"
    assert empty.json()["rows"] == []
    assert empty.json()["matched_record_count"] == 0
    assert "No matching records" in empty.json()["answer"]


def test_malformed_model_output_and_workspace_body_rejection(client):
    ws = _workspace(client, "Errors")
    _upload_csv(client, ws, "items.csv", "item_code,qty\nA,10\n")

    # Reject workspace_id in body
    rejected = client.post(
        "/api/v1/datasets/query",
        headers=_headers(ws),
        json={"question": "How many?", "workspace_id": ws["id"]},
    )
    assert rejected.status_code == 422

    # Malformed LLM output surfaces clean 502 error
    def broken_planner(_q, _cat, _do):
        raise StructuredError("invalid_model_output", "The assistant returned an invalid query plan.", status_code=502)

    client.app.dependency_overrides[get_structured_query_planner] = lambda: _ScriptedPlanner(broken_planner)
    bad = client.post("/api/v1/datasets/query", headers=_headers(ws), json={"question": "How many?"})
    assert bad.status_code == 502
    assert bad.json()["detail"]["code"] == "invalid_model_output"


def test_existing_document_rag_remains_intact_alongside_structured_queries(client):
    ws = _workspace(client, "RAG Coexistence")
    client.app.dependency_overrides[get_embedder] = lambda: _KeywordEmbedder()
    client.app.dependency_overrides[get_answer_model] = lambda: _ScriptedRagModel()

    doc = client.post(
        "/api/v1/documents",
        headers=_headers(ws),
        files={"file": ("policy.txt", b"Expense reports are due within 30 days.\n", "text/plain")},
    )
    assert doc.status_code == 201, doc.text
    _upload_csv(client, ws, "items.csv", "item_code,qty\nA,10\n")

    rag = client.post(
        "/api/v1/assistant/questions",
        headers=_headers(ws),
        json={"question": "When are expense reports due?"},
    )
    assert rag.status_code == 200, rag.text
    body = rag.json()
    assert body["insufficient_evidence"] is False
    assert "30 days" in body["answer"]
    assert len(body["citations"]) == 1
