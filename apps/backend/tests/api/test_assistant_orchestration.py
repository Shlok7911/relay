"""Evidence-only retrieval, workspace isolation, and R3.2 service integration."""

from uuid import UUID, uuid4

from relay.assistant.catalog import load_routing_catalog
from relay.assistant.orchestrator import orchestrate_question
from relay.assistant.plan import validate_routing_decision
from relay.assistant.schemas import RoutingDraft
from relay.core.config import Settings
from relay.knowledge.answer import retrieve_document_evidence
from relay.knowledge.eval.hashing import HashEmbedder
from relay.knowledge.pipeline import ingest_document
from relay.models.tables import Workspace
from relay.structured.query.catalog import WorkspaceCatalog
from relay.structured.query.plan import (
    AggregationSpec,
    FilterCondition,
    FilterGroup,
    PlannerDecision,
    StructuredQueryPlan,
    TableRef,
)
from relay.structured.query.service import answer_structured_question

LEAVE = "# Annual leave\n\nEmployees receive 22 days of annual leave each year.\n"


class _ValidatingRouter:
    def __init__(self, draft: RoutingDraft) -> None:
        self.draft = draft

    def route(self, question, catalog):
        return validate_routing_decision(self.draft, catalog)


class _ScriptedPlanner:
    def __init__(self, handler) -> None:
        self._handler = handler

    def plan(self, question: str, catalog: WorkspaceCatalog, *, date_order=None):
        return self._handler(question, catalog, date_order)


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        rag_chunk_size=80,
        rag_chunk_overlap=0,
        rag_top_k=5,
        rag_min_similarity=0.25,
        rag_retrieval_mode="vector",
        rag_rerank=False,
    )


def _workspace(session, name: str) -> Workspace:
    workspace = Workspace(name=name, slug=f"{name.lower()}-{uuid4().hex[:8]}")
    session.add(workspace)
    session.flush()
    return workspace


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


def _headers(workspace_id: str) -> dict[str, str]:
    return {"X-Workspace-Id": workspace_id}


def test_retrieve_document_evidence_skips_answer_generation(session, tmp_path):
    settings = _settings()
    owner = _workspace(session, "Evidence Owner")
    embedder = HashEmbedder()
    document = ingest_document(
        session,
        owner.id,
        "leave-policy.md",
        LEAVE.encode(),
        embedder=embedder,
        settings=settings,
        temp_root=tmp_path,
    )
    assert document.status == "ready"

    result = retrieve_document_evidence(
        session,
        owner.id,
        "What is the annual leave allowance?",
        embedder=embedder,
        settings=settings,
    )
    assert result.evidence
    assert all(item.document_id == document.id for item in result.evidence)
    assert any("22 days" in item.content for item in result.evidence)
    assert result.hits[0].filename == "leave-policy.md"
    assert result.evidence[0].marker == 1
    assert result.retrieval_method == "vector"


def test_retrieve_document_evidence_is_workspace_scoped(session, tmp_path):
    settings = _settings()
    owner = _workspace(session, "Owner")
    other = _workspace(session, "Other")
    embedder = HashEmbedder()
    ingest_document(
        session,
        owner.id,
        "leave-policy.md",
        LEAVE.encode(),
        embedder=embedder,
        settings=settings,
        temp_root=tmp_path,
    )

    hidden = retrieve_document_evidence(
        session,
        other.id,
        "What is the annual leave allowance?",
        embedder=embedder,
        settings=settings,
    )
    assert hidden.evidence == ()
    assert hidden.hits == ()
    assert all("22 days" not in item.content for item in hidden.hits)


def test_retrieve_document_evidence_honors_document_id_filter(session, tmp_path):
    settings = _settings()
    owner = _workspace(session, "Filter")
    embedder = HashEmbedder()
    leave = ingest_document(
        session,
        owner.id,
        "leave-policy.md",
        LEAVE.encode(),
        embedder=embedder,
        settings=settings,
        temp_root=tmp_path,
    )
    other = ingest_document(
        session,
        owner.id,
        "canteen.md",
        b"# Menu\nThe canteen serves grilled fish.\n",
        embedder=embedder,
        settings=settings,
        temp_root=tmp_path,
    )
    result = retrieve_document_evidence(
        session,
        owner.id,
        "What is the annual leave allowance?",
        embedder=embedder,
        settings=settings,
        document_ids=(leave.id,),
    )
    assert result.hits
    assert {item.document_id for item in result.hits} == {leave.id}
    assert other.id not in {item.document_id for item in result.hits}


def test_routing_catalog_is_workspace_metadata_only(session, tmp_path):
    settings = _settings()
    owner = _workspace(session, "Catalog")
    embedder = HashEmbedder()
    ingest_document(
        session,
        owner.id,
        "leave-policy.md",
        LEAVE.encode(),
        embedder=embedder,
        settings=settings,
        temp_root=tmp_path,
    )
    catalog = load_routing_catalog(session, owner.id)
    assert catalog.documents[0].filename == "leave-policy.md"
    assert catalog.documents[0].chunk_count > 0
    dumped = catalog.documents[0].model_dump()
    assert "content" not in dumped
    assert "excerpt" not in dumped


def test_orchestrator_calls_structured_query_service(session, client):
    created = client.post("/api/v1/workspaces", json={"name": "Orchestrated Query"})
    assert created.status_code == 201, created.text
    ws = created.json()
    uploaded = client.post(
        "/api/v1/datasets",
        headers=_headers(ws["id"]),
        files={
            "file": (
                "expenses.csv",
                (
                    "expense_id,department,expense_date,amount,currency\n"
                    "E-1,Engineering,2025-10-10,1200,QAR\n"
                    "E-2,Engineering,2025-11-15,800,QAR\n"
                ).encode("utf-8"),
                "text/csv",
            )
        },
    )
    assert uploaded.status_code == 201, uploaded.text
    workspace_id = UUID(ws["id"])

    def make_plan(_q, catalog: WorkspaceCatalog, _date_order):
        table = catalog.tables[0]
        amount = next(col for col in table.columns if col.source_name == "amount")
        currency = next(col for col in table.columns if col.source_name == "currency")
        return PlannerDecision(
            status="plan",
            interpreted_intent="Total QAR expenditure",
            plan=StructuredQueryPlan(
                interpreted_intent="Total QAR expenditure",
                source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
                aggregations=[
                    AggregationSpec(function="sum", table_id=table.id, column_id=amount.id, alias="total_qar")
                ],
                filters=FilterGroup(
                    logic="and",
                    conditions=[FilterCondition(table_id=table.id, column_id=currency.id, operator="eq", value="QAR")],
                ),
            ),
        )

    result = orchestrate_question(
        session,
        workspace_id,
        "How much did Engineering spend?",
        router=_ValidatingRouter(_draft("structured_data")),
        query_structured=lambda db, wid, question: answer_structured_question(
            db,
            wid,
            question,
            planner=_ScriptedPlanner(make_plan),
        ),
        parallel=False,
    )
    assert result.routing.route == "structured_data"
    assert result.structured_result is not None
    assert result.structured_result.status == "answered"
    assert result.structured_result.matched_record_count >= 1
    assert result.structured_result.datasets_used
    assert "workspace_id" not in result.structured_result.model_dump()


def test_orchestrator_propagates_structured_clarification(session, client):
    created = client.post("/api/v1/workspaces", json={"name": "Clarify Query"})
    assert created.status_code == 201, created.text
    ws = created.json()
    uploaded = client.post(
        "/api/v1/datasets",
        headers=_headers(ws["id"]),
        files={"file": ("expenses.csv", b"expense_id,amount,currency\nE-1,100,QAR\nE-2,50,USD\n", "text/csv")},
    )
    assert uploaded.status_code == 201, uploaded.text

    def clarify(_q, _catalog, _date_order):
        return PlannerDecision(
            status="clarification",
            interpreted_intent="Total expenditure",
            clarification_question="Which currency should I use?",
            clarification_options=["QAR", "USD"],
        )

    result = orchestrate_question(
        session,
        UUID(ws["id"]),
        "What's our total expenditure?",
        router=_ValidatingRouter(_draft("structured_data")),
        query_structured=lambda db, wid, question: answer_structured_question(
            db,
            wid,
            question,
            planner=_ScriptedPlanner(clarify),
        ),
        parallel=False,
    )
    assert result.structured_result is not None
    assert result.structured_result.status == "clarification_needed"
    assert result.structured_result.clarification_question == "Which currency should I use?"
    assert "QAR" in result.structured_result.clarification_options


def test_hybrid_orchestration_with_real_retrieval_and_structured_service(session, client, tmp_path):
    settings = _settings()
    created = client.post("/api/v1/workspaces", json={"name": "Hybrid Query"})
    assert created.status_code == 201, created.text
    ws = created.json()
    workspace_id = UUID(ws["id"])
    embedder = HashEmbedder()
    ingest_document(
        session,
        workspace_id,
        "leave-policy.md",
        LEAVE.encode(),
        embedder=embedder,
        settings=settings,
        temp_root=tmp_path,
    )
    uploaded = client.post(
        "/api/v1/datasets",
        headers=_headers(ws["id"]),
        files={"file": ("expenses.csv", b"expense_id,amount,currency\nE-1,100,QAR\n", "text/csv")},
    )
    assert uploaded.status_code == 201, uploaded.text

    def make_plan(_q, catalog: WorkspaceCatalog, _date_order):
        table = catalog.tables[0]
        amount = next(col for col in table.columns if col.source_name == "amount")
        currency = next(col for col in table.columns if col.source_name == "currency")
        return PlannerDecision(
            status="plan",
            interpreted_intent="Total QAR claims",
            plan=StructuredQueryPlan(
                interpreted_intent="Total QAR claims",
                source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
                aggregations=[
                    AggregationSpec(function="sum", table_id=table.id, column_id=amount.id, alias="total_qar")
                ],
                filters=FilterGroup(
                    logic="and",
                    conditions=[FilterCondition(table_id=table.id, column_id=currency.id, operator="eq", value="QAR")],
                ),
            ),
        )

    result = orchestrate_question(
        session,
        workspace_id,
        "What is the annual leave allowance, and how much have employees claimed?",
        router=_ValidatingRouter(_draft("hybrid")),
        embedder=embedder,
        settings=settings,
        planner=_ScriptedPlanner(make_plan),
        parallel=False,
    )
    assert result.routing.route == "hybrid"
    assert result.document_evidence is not None
    assert result.document_error is None
    excerpts = [item.excerpt for item in result.document_evidence.items] or [
        item.excerpt for item in result.document_evidence.hits
    ]
    assert any("22 days" in excerpt for excerpt in excerpts)
    assert result.structured_result is not None
    assert result.structured_result.status == "answered"
    assert result.document_error is None
    assert result.structured_error is None
