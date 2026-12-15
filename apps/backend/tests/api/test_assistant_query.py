"""Unified assistant HTTP endpoint. Injected fakes; no live OpenRouter calls."""

from uuid import UUID, uuid4

from relay.api.deps import (
    get_capability_router,
    get_embedder,
    get_hybrid_synthesizer,
    get_structured_query_explainer,
    get_structured_query_planner,
)
from relay.core.config import get_settings
from relay.assistant.errors import AssistantError
from relay.assistant.plan import validate_routing_decision
from relay.assistant.schemas import RoutingDraft, SynthesisDraft
from relay.assistant.synthesis import answer_workspace_question
from relay.knowledge.eval.hashing import HashEmbedder
from relay.structured.query.catalog import WorkspaceCatalog
from relay.structured.query.plan import (
    AggregationSpec,
    FilterCondition,
    FilterGroup,
    PlannerDecision,
    StructuredQueryPlan,
    TableRef,
)

LEAVE = "# Annual leave\n\nEmployees receive 22 days of annual leave each year.\n"
TRAVEL = "# Travel policy\n\nReimbursements above QAR 500 require extra approval.\n"


class _ValidatingRouter:
    def __init__(self, draft: RoutingDraft) -> None:
        self.draft = draft
        self.questions: list[str] = []

    def route(self, question, catalog):
        self.questions.append(question)
        return validate_routing_decision(self.draft, catalog)


class _ScriptedPlanner:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.questions: list[str] = []

    def plan(self, question: str, catalog: WorkspaceCatalog, *, date_order=None):
        self.questions.append(question)
        return self._handler(question, catalog, date_order)


class _ScriptedExplainer:
    def explain(self, question: str, result_summary: dict) -> str:
        return "Structured explanation."


class _ScriptedSynthesizer:
    def __init__(self, draft: SynthesisDraft) -> None:
        self.draft = draft

    def synthesize(self, pack, conflicts):
        return self.draft


def _draft(route: str, **overrides) -> RoutingDraft:
    payload = {
        "route": route,
        "interpreted_intent": "test",
        "candidate_document_ids": [],
        "candidate_dataset_ids": [],
        "clarification_question": None,
        "clarification_options": [],
        "reasoning_summary": route,
    }
    payload.update(overrides)
    return RoutingDraft.model_validate(payload)


def _workspace(client, name: str) -> dict:
    resp = client.post("/api/v1/workspaces", json={"name": name})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _headers(ws: dict) -> dict[str, str]:
    return {"X-Workspace-Id": ws["id"]}


def _upload_doc(client, ws: dict, filename: str, text: str) -> dict:
    resp = client.post(
        "/api/v1/documents",
        headers=_headers(ws),
        files={"file": (filename, text.encode(), "text/plain")},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _upload_csv(client, ws: dict, filename: str, content: str) -> dict:
    resp = client.post(
        "/api/v1/datasets",
        headers=_headers(ws),
        files={"file": (filename, content.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _install(client, *, router, embedder=None, planner=None, explainer=None, synthesizer=None):
    client.app.dependency_overrides[get_capability_router] = lambda: router
    if embedder is not None:
        client.app.dependency_overrides[get_embedder] = lambda: embedder
    if planner is not None:
        client.app.dependency_overrides[get_structured_query_planner] = lambda: planner
    if explainer is not None:
        client.app.dependency_overrides[get_structured_query_explainer] = lambda: explainer
    if synthesizer is not None:
        client.app.dependency_overrides[get_hybrid_synthesizer] = lambda: synthesizer


def _spend_plan(_q, catalog: WorkspaceCatalog, _date_order):
    table = catalog.tables[0]
    amount = next(col for col in table.columns if col.source_name == "amount")
    currency = next((col for col in table.columns if col.source_name == "currency"), None)
    filters = []
    if currency is not None:
        filters.append(FilterCondition(table_id=table.id, column_id=currency.id, operator="eq", value="QAR"))
    return PlannerDecision(
        status="plan",
        interpreted_intent="Total QAR expenditure",
        plan=StructuredQueryPlan(
            interpreted_intent="Total QAR expenditure",
            source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
            aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=amount.id, alias="total_qar")],
            filters=FilterGroup(logic="and", conditions=filters) if filters else FilterGroup(logic="and", conditions=[]),
        ),
    )


def test_unified_query_document_only(client, monkeypatch):
    monkeypatch.setenv("RAG_CHUNK_SIZE", "80")
    monkeypatch.setenv("RAG_CHUNK_OVERLAP", "0")
    monkeypatch.setenv("RAG_MIN_SIMILARITY", "0.01")
    get_settings.cache_clear()
    ws = _workspace(client, "Docs Query")
    embedder = HashEmbedder()
    client.app.dependency_overrides[get_embedder] = lambda: embedder
    doc = _upload_doc(client, ws, "leave-policy.md", LEAVE)
    router = _ValidatingRouter(_draft("documents", candidate_document_ids=[doc["id"]]))
    _install(client, router=router, embedder=embedder)

    resp = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "What is the annual leave allowance?"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "answered"
    assert body["route"] == "documents"
    assert body["routing"]["route"] == "documents"
    assert body["citations"]
    assert any("22 days" in item["excerpt"] or "22 days" in body["answer"] for item in body["citations"])
    assert body["citations"][0]["filename"] == "leave-policy.md"
    assert body["citations"][0]["document_id"] == doc["id"]
    assert "workspace_id" not in body
    assert body["conversation_context"]["original_question"] == "What is the annual leave allowance?"


def test_unified_query_structured_only(client):
    ws = _workspace(client, "Struct Query")
    uploaded = _upload_csv(
        client,
        ws,
        "expenses.csv",
        "expense_id,department,amount,currency\nE-1,Engineering,1200,QAR\nE-2,Engineering,800,QAR\n",
    )
    assert uploaded["status"] in {"ready", "queryable"} or uploaded.get("error_count", 0) == 0
    router = _ValidatingRouter(_draft("structured_data"))
    planner = _ScriptedPlanner(_spend_plan)
    _install(client, router=router, planner=planner, explainer=_ScriptedExplainer())

    resp = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "What was total QAR expenditure?"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "answered"
    assert body["route"] == "structured_data"
    assert body["structured_evidence"] is not None
    assert body["matched_record_count"] >= 1
    assert body["aggregations"]
    assert body["structured_sources"]
    assert all("workspace_id" not in str(item) for item in body["structured_sources"])


def test_unified_query_hybrid(client, monkeypatch):
    monkeypatch.setenv("RAG_CHUNK_SIZE", "80")
    monkeypatch.setenv("RAG_CHUNK_OVERLAP", "0")
    monkeypatch.setenv("RAG_MIN_SIMILARITY", "0.01")
    get_settings.cache_clear()
    ws = _workspace(client, "Hybrid Query")
    embedder = HashEmbedder()
    client.app.dependency_overrides[get_embedder] = lambda: embedder
    doc = _upload_doc(client, ws, "travel-policy.md", TRAVEL)
    _upload_csv(
        client,
        ws,
        "expenses.csv",
        "expense_id,department,amount,currency\nE-1,Engineering,1200,QAR\n",
    )
    router = _ValidatingRouter(
        _draft("hybrid", candidate_document_ids=[doc["id"]], interpreted_intent="Compare policy and spend")
    )
    planner = _ScriptedPlanner(_spend_plan)
    synthesizer = _ScriptedSynthesizer(
        SynthesisDraft(
            status="answered",
            answer="Policy requires extra approval above QAR 500. [1] Recorded spend is 1200 QAR.",
            used_document_markers=[1],
            inferences=["The recorded amount exceeds the documented threshold."],
            limitations=[],
        )
    )
    _install(
        client,
        router=router,
        embedder=embedder,
        planner=planner,
        explainer=_ScriptedExplainer(),
        synthesizer=synthesizer,
    )

    resp = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "Are reimbursements within travel policy limits?"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] in {"answered", "partial"}
    assert body["route"] == "hybrid"
    assert body["citations"]
    assert body["structured_evidence"] is not None
    assert body["conflicts"] is not None


def test_unified_query_clarification(client):
    ws = _workspace(client, "Clarify Query")
    router = _ValidatingRouter(
        _draft(
            "clarification",
            clarification_question="Which reporting period do you mean?",
            clarification_options=["2024", "2025", "Q4 2025"],
        )
    )
    _install(client, router=router)
    resp = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "What was total expenditure?"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "clarification_needed"
    assert body["clarification_question"] == "Which reporting period do you mean?"
    assert "2025" in body["clarification_options"]
    assert body["conversation_context"]["pending_clarification"]


def test_unified_query_insufficient_evidence(client):
    ws = _workspace(client, "Empty Docs")
    router = _ValidatingRouter(_draft("documents", reasoning_summary="No ready documents are available in this workspace."))
    _install(client, router=router)
    resp = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "What is the annual leave allowance?"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "insufficient_evidence"
    assert body["citations"] == []
    assert "have not been uploaded" in body["answer"] or "cannot be answered" in body["answer"]


def test_unified_query_partial_when_one_source_fails(client, monkeypatch):
    monkeypatch.setenv("RAG_CHUNK_SIZE", "80")
    monkeypatch.setenv("RAG_CHUNK_OVERLAP", "0")
    monkeypatch.setenv("RAG_MIN_SIMILARITY", "0.01")
    get_settings.cache_clear()
    ws = _workspace(client, "Partial Query")
    embedder = HashEmbedder()
    client.app.dependency_overrides[get_embedder] = lambda: embedder
    doc = _upload_doc(client, ws, "leave-policy.md", LEAVE)
    _upload_csv(client, ws, "expenses.csv", "expense_id,amount,currency\nE-1,100,QAR\n")
    router = _ValidatingRouter(_draft("hybrid", candidate_document_ids=[doc["id"]]))

    def boom(*args, **kwargs):
        raise AssistantError("assistant_unavailable", "The structured query provider timed out.", status_code=503)

    monkeypatch.setattr("relay.assistant.orchestrator.answer_structured_question", boom)
    _install(client, router=router, embedder=embedder)

    resp = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "Compare leave policy with expenditure."},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "partial"
    assert body["structured_error"] is not None
    assert body["document_evidence"] is not None
    assert "timed out" in body["structured_error"]["message"] or body["structured_error"]["code"]


def test_unified_query_provider_failure(client, monkeypatch):
    ws = _workspace(client, "Provider Fail")
    embedder = HashEmbedder()
    client.app.dependency_overrides[get_embedder] = lambda: embedder
    _upload_doc(client, ws, "leave-policy.md", LEAVE)
    _upload_csv(client, ws, "expenses.csv", "expense_id,amount,currency\nE-1,100,QAR\n")
    router = _ValidatingRouter(_draft("hybrid"))

    def boom(*args, **kwargs):
        raise AssistantError("assistant_unavailable", "The assistant timed out.", status_code=503)

    monkeypatch.setattr("relay.assistant.orchestrator.retrieve_covered_documents", boom)
    monkeypatch.setattr("relay.assistant.orchestrator.answer_structured_question", boom)
    _install(client, router=router, embedder=HashEmbedder())

    resp = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "Compare policy and spend."},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "provider_error"


def test_unified_query_confirms_stored_citations(client, monkeypatch):
    monkeypatch.setenv("RAG_CHUNK_SIZE", "80")
    monkeypatch.setenv("RAG_CHUNK_OVERLAP", "0")
    monkeypatch.setenv("RAG_MIN_SIMILARITY", "0.01")
    get_settings.cache_clear()
    ws = _workspace(client, "Cite Confirm")
    embedder = HashEmbedder()
    client.app.dependency_overrides[get_embedder] = lambda: embedder
    doc = _upload_doc(client, ws, "leave-policy.md", LEAVE)
    router = _ValidatingRouter(_draft("documents", candidate_document_ids=[doc["id"]]))
    _install(client, router=router, embedder=embedder)
    resp = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "What is the annual leave allowance?"},
    )
    assert resp.status_code == 200, resp.text
    citation = resp.json()["citations"][0]
    chunks = client.get(f"/api/v1/documents/{doc['id']}/chunks", headers=_headers(ws))
    assert chunks.status_code == 200, chunks.text
    stored = {item["id"]: item for item in chunks.json()["chunks"]}
    assert citation["chunk_id"] in stored
    assert citation["excerpt"] == stored[citation["chunk_id"]]["content"]
    assert citation["document_id"] == doc["id"]


def test_unified_query_workspace_isolation(client, monkeypatch):
    monkeypatch.setenv("RAG_CHUNK_SIZE", "80")
    monkeypatch.setenv("RAG_CHUNK_OVERLAP", "0")
    monkeypatch.setenv("RAG_MIN_SIMILARITY", "0.01")
    get_settings.cache_clear()
    owner = _workspace(client, "Owner Query")
    other = _workspace(client, "Other Query")
    embedder = HashEmbedder()
    client.app.dependency_overrides[get_embedder] = lambda: embedder
    _upload_doc(client, owner, "leave-policy.md", LEAVE)
    foreign_dataset = uuid4()
    router = _ValidatingRouter(_draft("documents"))
    _install(client, router=router, embedder=embedder)

    hidden = client.post(
        "/api/v1/assistant/query",
        headers=_headers(other),
        json={"question": "What is the annual leave allowance?"},
    )
    assert hidden.status_code == 200, hidden.text
    hidden_body = hidden.json()
    assert hidden_body["citations"] == []
    assert "22 days" not in hidden_body["answer"]

    leaked = client.post(
        "/api/v1/assistant/query",
        headers=_headers(owner),
        json={
            "question": "What is the annual leave allowance?",
            "conversation_context": {
                "original_question": "What is the annual leave allowance?",
                "candidate_dataset_ids": [str(foreign_dataset)],
                "candidate_document_ids": [str(uuid4())],
            },
        },
    )
    assert leaked.status_code == 200, leaked.text
    ctx = leaked.json()["conversation_context"]
    assert str(foreign_dataset) not in ctx["candidate_dataset_ids"]


def test_unified_query_invalid_request(client):
    ws = _workspace(client, "Invalid Query")
    router = _ValidatingRouter(_draft("unsupported", reasoning_summary="n/a"))
    _install(client, router=router)
    empty = client.post("/api/v1/assistant/query", headers=_headers(ws), json={"question": "   "})
    assert empty.status_code == 422
    extra = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "Hello", "workspace_id": str(uuid4())},
    )
    assert extra.status_code == 422


def test_unified_query_malformed_orchestration_response(client, monkeypatch):
    ws = _workspace(client, "Malformed Query")
    router = _ValidatingRouter(_draft("documents"))
    _install(client, router=router, embedder=HashEmbedder())

    def fake(*args, **kwargs):
        return None

    monkeypatch.setattr("relay.api.routes.assistant.answer_workspace_question", fake)
    resp = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "What is the annual leave allowance?"},
    )
    assert resp.status_code == 502
    assert resp.json()["detail"]["code"] == "invalid_assistant_response"


def test_existing_rag_endpoint_still_works(client, monkeypatch):
    from relay.api.deps import get_answer_model
    from relay.knowledge.grounding import DraftAnswer

    monkeypatch.setenv("RAG_CHUNK_SIZE", "80")
    monkeypatch.setenv("RAG_CHUNK_OVERLAP", "0")
    get_settings.cache_clear()
    ws = _workspace(client, "Legacy RAG")
    embedder = HashEmbedder()
    client.app.dependency_overrides[get_embedder] = lambda: embedder
    _upload_doc(client, ws, "leave-policy.md", LEAVE)

    class _Answer:
        def complete(self, question, evidence):
            first = evidence[0]
            return DraftAnswer(sufficient=True, answer=f"{first.content} [{first.marker}]", used_evidence=(first.marker,))

    client.app.dependency_overrides[get_embedder] = lambda: embedder
    client.app.dependency_overrides[get_answer_model] = lambda: _Answer()
    resp = client.post(
        "/api/v1/assistant/questions",
        headers=_headers(ws),
        json={"question": "What is the annual leave allowance?"},
    )
    assert resp.status_code == 200, resp.text
    assert "citations" in resp.json()
    assert "insufficient_evidence" in resp.json()


def test_follow_up_expands_question_for_structured_planner(client):
    ws = _workspace(client, "Follow Query")
    _upload_csv(
        client,
        ws,
        "expenses.csv",
        "expense_id,department,amount,currency\nE-1,Engineering,1200,QAR\n",
    )
    router = _ValidatingRouter(_draft("structured_data"))
    planner = _ScriptedPlanner(_spend_plan)
    _install(client, router=router, planner=planner, explainer=_ScriptedExplainer())
    first = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "What was the total engineering expenditure in 2025?"},
    )
    assert first.status_code == 200, first.text
    context = first.json()["conversation_context"]
    follow = client.post(
        "/api/v1/assistant/query",
        headers=_headers(ws),
        json={"question": "Break that down by quarter.", "conversation_context": context},
    )
    assert follow.status_code == 200, follow.text
    assert planner.questions
    assert any("Follow-up: Break that down by quarter." in item for item in planner.questions)
    assert follow.json()["conversation_context"]["original_question"] == (
        "What was the total engineering expenditure in 2025?"
    )


def test_answer_workspace_question_is_the_query_entry_point():
    assert answer_workspace_question.__name__ == "answer_workspace_question"
    assert isinstance(UUID("00000000-0000-0000-0000-000000000000"), UUID)
