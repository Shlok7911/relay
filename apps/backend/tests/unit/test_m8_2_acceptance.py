"""Context must not outrank a new question, and a department count must keep its filter."""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from relay.assistant.context import prefer_established_documents, prepare_turn
from relay.assistant.converse import document_prose
from relay.assistant.http import to_query_response
from relay.assistant.schemas import (
    AnswerCitation,
    AssistantAnswer,
    ConversationContext,
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    EvidencePack,
    RoutingDecision,
    StructuredEvidenceBundle,
    StructuredSourceRef,
)
from relay.assistant.synthesis import compose_assistant_answer
from relay.assistant.schemas import OrchestrationResult
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.compiler import compile_plan
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.intelligence import _ranked, build_plan, understand_question
from relay.structured.query.validate import validate_plan

TODAY = date(2026, 6, 1)
LEAVE = "What does our leave policy say?"
MATRIX = "Give me the full leave entitlement matrix."
RANK = "Which department has the highest employee count?"
LOW = "Which department has the lowest employee count?"


def _column(table_id, name, inferred_type, role=None, ordinal=0):
    return CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=ordinal,
        source_name=name,
        inferred_type=inferred_type,
        semantic_role=role,
        semantic_label=None,
        semantic_confidence=0.9 if role else None,
        semantic_origin="system" if role else "unresolved",
        validation_status="inferred" if role else "unresolved",
        null_count=0,
        distinct_count=4,
        duplicate_count=1,
    )


def _table(name, specs, domain=None):
    table_id = uuid4()
    columns = tuple(
        _column(table_id, spec[0], spec[1], spec[2] if len(spec) > 2 else None, index)
        for index, spec in enumerate(specs)
    )
    return CatalogTable(
        id=table_id,
        dataset_id=uuid4(),
        dataset_name=name,
        version_id=uuid4(),
        version_number=1,
        filename=f"{name}.csv",
        name=name,
        position=0,
        row_count=10,
        column_count=len(columns),
        blank_row_count=0,
        suggested_domain=domain,
        domain_confidence=0.9 if domain else None,
        columns=columns,
    )


def _roster(name: str):
    return _table(
        name,
        [
            ("employee_id", "string", None),
            ("department", "string", "department"),
            ("given_name", "string", None),
        ],
        domain="employees",
    )


def _catalog(*tables: CatalogTable) -> WorkspaceCatalog:
    return WorkspaceCatalog(tables=tables)


def _leave_context(**overrides) -> ConversationContext:
    payload = dict(
        original_question=LEAVE,
        interpreted_intent="Leave policy",
        last_route="documents",
        last_status="answered",
        candidate_document_ids=[uuid4()],
        subject_label="leave policy",
        subject_kind="topic",
    )
    payload.update(overrides)
    return ConversationContext(**payload)


def _selected_document_context() -> ConversationContext:
    return _leave_context(
        original_question=MATRIX,
        interpreted_intent="Leave entitlement matrix",
        pending_clarification=None,
        pending_options=[],
        candidate_document_ids=[uuid4()],
    )


def test_leave_matrix_reuses_the_document_already_in_the_conversation():
    context = _leave_context()
    turn = prepare_turn(MATRIX, context, today=TODAY)
    assert turn.kind == "independent"
    assert LEAVE not in turn.retrieval_question
    routing = RoutingDecision(
        route="clarification",
        interpreted_intent="Leave matrix",
        clarification_question="Which document contains the complete leave entitlement matrix?",
        clarification_options=(
            "benefits_policy.md",
            "visitor_access.md",
            "request_steps.md",
        ),
    )
    chosen = prefer_established_documents(MATRIX, context, routing)
    assert chosen.route == "documents"
    assert chosen.candidate_document_ids == tuple(context.candidate_document_ids)
    assert chosen.clarification_question is None


def test_a_ranking_question_does_not_keep_the_selected_document():
    context = _selected_document_context()
    turn = prepare_turn(RANK, context, today=TODAY)
    assert turn.kind == "independent"
    assert turn.use_memory is False
    assert "Follow-up:" not in turn.retrieval_question
    assert MATRIX not in turn.retrieval_question
    found = understand_question(
        f"{MATRIX}\nFollow-up: {RANK}",
        _catalog(_roster("crew_roster")),
        today=TODAY,
    )
    assert found.action == "answer"
    assert found.metric_id == "employee_count"
    assert found.extreme == "max"
    assert "department" in found.group_by
    assert not any(item.kind == "department" for item in found.filters)


def test_department_count_keeps_the_named_department_in_sql():
    roster = _roster("crew_roster")
    catalog = _catalog(roster)
    questions = (
        "How many employees are in Engineering?",
        "How many employees are in Harbor?",
        "How many employees are in Finance & Legal?",
    )
    for question in questions:
        found = understand_question(question, catalog, today=TODAY)
        assert found.action == "answer", question
        assert found.aggregation == "count"
        assert found.extreme is None
        filters = [item for item in found.filters if item.kind == "department"]
        assert len(filters) == 1, question
        assert filters[0].operator == "eq"
        assert filters[0].value in question
        plan = build_plan(found, found.primary)
        assert plan is not None
        assert plan.aggregations[0].distinct is True
        assert plan.aggregations[0].function == "count"
        validated = validate_plan(plan, catalog)
        compiled = compile_plan(validated, uuid4())
        sql = str(compiled.main_select.compile(compile_kwargs={"literal_binds": True}))
        assert "COUNT" in sql.upper()
        assert "DISTINCT" in sql.upper()
        assert filters[0].value.lower() in sql.lower()
        assert "source_values ->> 1" in sql


def test_an_unfiltered_headcount_does_not_invent_a_department():
    found = understand_question("How many employees are there in total?", _catalog(_roster("crew_roster")), today=TODAY)
    assert found.action == "answer"
    assert not any(item.kind == "department" for item in found.filters)


def test_engineering_count_then_another_department_replaces_the_filter_and_keeps_the_roster():
    primary = _roster("crew_roster")
    other = _roster("people_list")
    catalog = _catalog(primary, other)
    context = ConversationContext(
        original_question="How many employees are in Engineering?",
        last_route="structured_data",
        last_status="answered",
        candidate_dataset_ids=[primary.dataset_id],
        structured_memory=StructuredMemory(
            metric_id="employee_count",
            aggregation="count",
            dataset_name="crew_roster",
            filters=[{"kind": "department", "operator": "eq", "value": "Engineering"}],
        ),
    )
    turn = prepare_turn("How many employees are in Harbor?", context, today=TODAY)
    assert turn.kind == "structured_follow_up"
    assert turn.use_memory is True
    found = understand_question(turn.retrieval_question, catalog, today=TODAY, memory=context.structured_memory)
    assert found.action == "answer"
    assert found.primary is not None
    assert found.primary.table.dataset_name == "crew_roster"
    filters = [item for item in found.filters if item.kind == "department"]
    assert [item.value for item in filters] == ["Harbor"]


def test_highest_and_lowest_counts_name_every_tie():
    roster = _roster("crew_roster")
    rows = (
        {"department": "Harbor", "record_count": 4},
        {"department": "Delta", "record_count": 4},
        {"department": "Inlet", "record_count": 9},
        {"department": "North", "record_count": 9},
    )
    highest = understand_question(RANK, _catalog(roster), today=TODAY)
    high_answer, high_rows, _columns = _ranked(highest, highest.primary, SimpleNamespace(rows=rows), per_period=False)
    assert "Inlet and North are tied for the highest employee count at 9" in high_answer
    assert {row["group"] for row in high_rows} == {"Inlet", "North"}
    lowest = understand_question(LOW, _catalog(roster), today=TODAY)
    low_answer, low_rows, _columns = _ranked(lowest, lowest.primary, SimpleNamespace(rows=rows), per_period=False)
    assert "Harbor and Delta are tied for the lowest employee count at 4" in low_answer
    assert {row["group"] for row in low_rows} == {"Harbor", "Delta"}


def test_two_documents_without_prior_evidence_still_ask_which_file():
    routing = RoutingDecision(
        route="clarification",
        clarification_question="Which document contains the visitor entitlement matrix?",
        clarification_options=("visitor_access.md", "studio_rules.md"),
    )
    chosen = prefer_established_documents(MATRIX, None, routing)
    assert chosen.route == "clarification"
    fresh = prefer_established_documents(
        "Give me the full travel matrix.",
        _leave_context(original_question=LEAVE),
        RoutingDecision(
            route="clarification",
            clarification_question="Which document contains the travel matrix?",
            clarification_options=("travel_policy.md", "expense_policy.md"),
        ),
    )
    assert fresh.route == "clarification"


def test_a_full_matrix_keeps_qualifications_and_names_a_missing_matrix():
    matrix = """
## Allowance matrix
| Item | Standard allowance | Evidence required | Approver |
|---|---|---|---|
| Laptop | 1 device every 3 years | Asset form | IT |
| Monitor | 2 displays per desk | None | IT |

Unused allowance cannot be carried past 31 March unless a local rule requires otherwise.
""".strip()
    pack = EvidencePack(
        question="Give me the full entitlement matrix.",
        route="documents",
        documents=DocumentEvidenceBundle(
            question="Give me the full entitlement matrix.",
            items=(
                DocumentEvidenceItem(
                    marker=1,
                    document_id=uuid4(),
                    chunk_id=uuid4(),
                    filename="benefits_policy.md",
                    section="Allowance matrix",
                    chunk_index=0,
                    excerpt=matrix,
                    similarity=0.9,
                ),
            ),
        ),
    )
    prose = document_prose(pack, ())
    assert "Evidence required" in prose
    assert "Approver" in prose
    assert "unless a local rule requires otherwise" in prose
    procedure = EvidencePack(
        question="Give me the full entitlement matrix.",
        route="documents",
        documents=DocumentEvidenceBundle(
            question="Give me the full entitlement matrix.",
            items=(
                DocumentEvidenceItem(
                    marker=1,
                    document_id=uuid4(),
                    chunk_id=uuid4(),
                    filename="request_steps.md",
                    section="Steps",
                    chunk_index=0,
                    excerpt="Submit the request in the portal. A manager approves the request before it starts.",
                    similarity=0.8,
                ),
            ),
        ),
    )
    missing = document_prose(procedure, ())
    assert "does not include a matrix" in missing


def test_serialized_response_omits_empty_citations_and_keeps_real_provenance():
    document_id = uuid4()
    chunk_id = uuid4()
    dataset_id = uuid4()
    version_id = uuid4()
    blank = StructuredSourceRef(
        dataset_id=uuid4(),
        dataset_name=" ",
        version_id=uuid4(),
        version_number=1,
        table_id=uuid4(),
        table_name="unused",
    )
    source = StructuredSourceRef(
        dataset_id=dataset_id,
        dataset_name="crew_roster",
        version_id=version_id,
        version_number=4,
        table_id=uuid4(),
        table_name="people",
        filename="crew_roster.csv",
    )
    empty_item = DocumentEvidenceItem(
        marker=1,
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename="empty.md",
        chunk_index=0,
        excerpt="| --- |",
        similarity=0.1,
    )
    real_item = DocumentEvidenceItem(
        marker=2,
        document_id=document_id,
        chunk_id=chunk_id,
        filename="benefits_policy.md",
        section="Allowance matrix",
        chunk_index=1,
        excerpt="Laptop is 1 device every 3 years.",
        similarity=0.9,
    )
    answer = AssistantAnswer(
        status="answered",
        question="How many employees are in Harbor?",
        answer="Employee count: Harbor: 6.\n\n**Sources & Evidence**\n-\n-\n-",
        route="structured_data",
        citations=(
            AnswerCitation(
                marker=1,
                document_id=empty_item.document_id,
                chunk_id=empty_item.chunk_id,
                filename=empty_item.filename,
                chunk_index=0,
                excerpt=empty_item.excerpt,
                similarity=0.1,
            ),
            AnswerCitation(
                marker=2,
                document_id=document_id,
                chunk_id=chunk_id,
                filename="benefits_policy.md",
                section="Allowance matrix",
                chunk_index=1,
                excerpt="Laptop is 1 device every 3 years.",
                similarity=0.9,
            ),
        ),
        structured_sources=(blank, source),
        structured_evidence=StructuredEvidenceBundle(
            status="answered",
            sources=(blank, source),
            aggregations=(),
            matched_record_count=6,
        ),
        document_evidence=DocumentEvidenceBundle(
            question="How many employees are in Harbor?",
            items=(empty_item, real_item),
            hits=(empty_item,),
        ),
    )
    payload = to_query_response(answer, ConversationContext()).model_dump(mode="json")
    assert [item["filename"] for item in payload["citations"]] == ["benefits_policy.md"]
    assert payload["citations"][0]["excerpt"] == "Laptop is 1 device every 3 years."
    assert payload["citations"][0]["section"] == "Allowance matrix"
    assert [item["dataset_name"] for item in payload["structured_sources"]] == ["crew_roster"]
    assert payload["structured_sources"][0]["version_number"] == 4
    evidence = payload["document_evidence"]
    assert [item["filename"] for item in evidence["items"]] == ["benefits_policy.md"]
    assert evidence["hits"] == []
    assert [item["dataset_name"] for item in payload["structured_evidence"]["sources"]] == ["crew_roster"]
    assert "Sources & Evidence" not in payload["answer"]
    for item in payload["citations"] + evidence["items"] + evidence["hits"]:
        assert item["filename"].strip()
        assert item["excerpt"].strip()
        assert item["excerpt"] != "| --- |"


def test_document_answer_cards_survive_composition():
    excerpt = "Day desk access is 4 visits a month and expires on 30 June unless security records an extension."
    item = DocumentEvidenceItem(
        marker=1,
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename="visitor_access.md",
        section="Passes",
        chunk_index=0,
        excerpt=excerpt,
        similarity=0.91,
    )
    answer = compose_assistant_answer(
        OrchestrationResult(
            question="What does our visitor policy say?",
            routing=RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="Visitor policy"),
            document_evidence=DocumentEvidenceBundle(question="What does our visitor policy say?", items=(item,)),
        )
    )
    payload = to_query_response(answer, ConversationContext()).model_dump(mode="json")
    assert payload["citations"]
    assert payload["citations"][0]["filename"] == "visitor_access.md"
    assert "30 June" in payload["citations"][0]["excerpt"]
    assert payload["document_evidence"]["items"]
