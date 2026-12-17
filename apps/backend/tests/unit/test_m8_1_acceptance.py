"""Live-acceptance regressions: prose, citations, and dataset selection.

Fixtures use independent names. They do not encode a production workspace.
"""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from relay.assistant.http import to_query_response
from relay.assistant.presentation import wants_detailed_answer
from relay.assistant.schemas import (
    AnswerCitation,
    AssistantAnswer,
    ConversationContext,
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    OrchestrationResult,
    RoutingDecision,
    StructuredEvidenceBundle,
    StructuredSourceRef,
)
from relay.assistant.synthesis import compose_assistant_answer
from relay.schemas.structured_query import (
    AggregationDetailView,
    DatasetSourceRefView,
    ExecutionMetadataView,
    ResultColumnView,
    StructuredQueryResponse,
)
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.intelligence import _ranked, build_plan, understand_question


STUDIO = """
## 3. Access matrix
| Pass | Baseline | Evidence required | Approval |
|---|---|---|---|
| Day desk | 4 visits a month | Host note | Reception |
| Week desk | 12 visits a month | Host note | Reception |
| Resident desk | 40 visits a year | Contract | Security |
| Guest desk | 1 visit | Invitation | Reception |
| Overflow desk | 2 visits a year | Manager note | Facilities |

A pass ends on 30 September unless facilities records an extension.
""".strip()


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
        version_number=2,
        filename=f"{name}.csv",
        name=name,
        position=0,
        row_count=8,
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
            ("person_id", "string", None),
            ("department", "string", "department"),
            ("given_name", "string", None),
        ],
        domain="employees",
    )


def _branch_register():
    return _table(
        "branch_register",
        [
            ("department", "string", "department"),
            ("headcount", "integer", None),
            ("lead_name", "string", None),
        ],
        domain="departments",
    )


def _item(excerpt: str, *, marker: int = 1, filename: str = "studio_access.md") -> DocumentEvidenceItem:
    return DocumentEvidenceItem(
        marker=marker,
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename=filename,
        section="3. Access matrix",
        chunk_index=marker - 1,
        excerpt=excerpt,
        similarity=0.9,
    )


def _documents(question: str, *items: DocumentEvidenceItem) -> OrchestrationResult:
    return OrchestrationResult(
        question=question,
        routing=RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="Policy"),
        document_evidence=DocumentEvidenceBundle(question=question, items=items),
    )


def test_ordinary_document_answer_connects_related_facts():
    answer = compose_assistant_answer(_documents("What does our studio policy say?", _item(STUDIO)))
    text = answer.answer
    assert "Day desk is 4 visits a month" in text
    assert "Week desk is 12 visits a month" in text
    assert ", and " in text
    assert "Evidence required" not in text
    assert "Approval" not in text
    assert "Access matrix" not in text
    assert "unless facilities records an extension" in text
    assert text.lower().count("day desk") == 1
    assert answer.citations
    assert answer.citations[0].excerpt == STUDIO


class _Scripted:
    def __init__(self, draft) -> None:
        self._draft = draft

    def synthesize(self, pack, conflicts):
        return self._draft


def test_a_colon_list_of_table_rows_is_rewritten_as_one_sentence():
    from relay.assistant.schemas import SynthesisDraft

    dumped = (
        "Day desk: 4 visits a month. Week desk: 12 visits a month. "
        "Resident desk: 40 visits a year. Guest desk: 1 visit."
    )
    answer = compose_assistant_answer(
        _documents("What does our studio policy say?", _item(STUDIO)),
        synthesizer=_Scripted(
            SynthesisDraft(
                status="answered",
                answer=dumped,
                used_document_markers=[1],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    )
    assert "Day desk is 4 visits a month" in answer.answer
    assert ", and " in answer.answer
    assert "Evidence required" not in answer.answer


def test_full_matrix_request_keeps_every_relevant_column():
    question = "Give me the full studio access matrix"
    assert wants_detailed_answer(question)
    answer = compose_assistant_answer(_documents(question, _item(STUDIO)))
    text = answer.answer
    assert "Evidence required" in text
    assert "Approval" in text
    assert "Overflow desk" in text
    assert "Guest desk" in text
    assert "Host note" in text
    assert "unless facilities records an extension" in text
    assert "Access matrix" not in text or text.lower().count("access matrix") <= 1


def test_document_answer_drops_empty_citation_entries():
    answer = compose_assistant_answer(
        _documents(
            "What does our studio policy say?",
            _item("\n| --- | --- |", marker=1, filename="blank.md"),
            _item("Day desk access is 4 visits a month.", marker=2, filename="studio_access.md"),
        )
    )
    assert answer.citations
    assert all(item.filename != "blank.md" for item in answer.citations)
    assert all(item.excerpt.strip() for item in answer.citations)
    assert any("4 visits a month" in item.excerpt for item in answer.citations)


def test_structured_answer_drops_empty_citations_and_keeps_provenance():
    source = DatasetSourceRefView(
        dataset_id=uuid4(),
        dataset_name="crew_roster",
        version_id=uuid4(),
        version_number=3,
        table_id=uuid4(),
        table_name="people",
        filename="crew_roster.csv",
    )
    blank = DatasetSourceRefView(
        dataset_id=uuid4(),
        dataset_name=" ",
        version_id=uuid4(),
        version_number=1,
        table_id=uuid4(),
        table_name=" ",
        filename="blank.csv",
    )
    response = StructuredQueryResponse(
        status="answered",
        question="How many people are in each department?",
        interpreted_intent="People by department",
        answer="There are 11 people across 2 departments.",
        datasets_used=[source, blank],
        columns=[
            ResultColumnView(key="department", label="Department", data_type="string"),
            ResultColumnView(key="record_count", label="People", data_type="integer", is_aggregation=True),
        ],
        aggregations=[
            AggregationDetailView(
                alias="record_count",
                label="COUNT(DISTINCT person_id)",
                function="count",
                table_id=source.table_id,
                table_name="people",
                column_id=uuid4(),
                column_name="person_id",
                value=11,
            )
        ],
        rows=[{"department": "Harbor", "record_count": 7}, {"department": "Delta", "record_count": 4}],
        row_count=2,
        matched_record_count=11,
        grounded_answer=True,
        execution=ExecutionMetadataView(duration_ms=2, statement_timeout_ms=8000, row_limit=50),
    )
    answer = compose_assistant_answer(
        OrchestrationResult(
            question="How many people are in each department?",
            routing=RoutingDecision(
                route="hybrid",
                required_capabilities=("documents", "structured_data"),
                interpreted_intent="People by department",
            ),
            document_evidence=DocumentEvidenceBundle(
                question="How many people are in each department?",
                items=(_item("| --- |", filename="empty.md"),),
            ),
            structured_result=response,
        )
    )
    assert answer.citations == ()
    assert [item.dataset_name for item in answer.structured_sources] == ["crew_roster"]
    assert answer.structured_sources[0].version_number == 3
    assert answer.structured_evidence is not None
    assert answer.structured_evidence.aggregations[0].label == "COUNT(DISTINCT person_id)"
    assert answer.structured_evidence.aggregations[0].function == "count"


def test_http_boundary_drops_empty_citations_and_blank_sources():
    document_id = uuid4()
    chunk_id = uuid4()
    dataset_id = uuid4()
    blank_source = StructuredSourceRef(
        dataset_id=uuid4(),
        dataset_name=" ",
        version_id=uuid4(),
        version_number=1,
        table_id=uuid4(),
        table_name="unused",
        filename="unused.csv",
    )
    real_source = StructuredSourceRef(
        dataset_id=dataset_id,
        dataset_name="crew_roster",
        version_id=uuid4(),
        version_number=3,
        table_id=uuid4(),
        table_name="people",
        filename="crew_roster.csv",
    )
    answer = AssistantAnswer(
        status="answered",
        question="How many people are in each department?",
        answer="There are 11 people across 2 departments.",
        route="hybrid",
        citations=(
            AnswerCitation(
                marker=1,
                document_id=uuid4(),
                chunk_id=uuid4(),
                filename="empty.md",
                chunk_index=0,
                excerpt="| --- |",
                similarity=0.2,
            ),
            AnswerCitation(
                marker=2,
                document_id=document_id,
                chunk_id=chunk_id,
                filename="studio_access.md",
                chunk_index=1,
                excerpt="Day desk access is 4 visits a month.",
                similarity=0.8,
            ),
        ),
        structured_sources=(blank_source, real_source),
        structured_evidence=StructuredEvidenceBundle(
            status="answered",
            sources=(blank_source, real_source),
            matched_record_count=11,
        ),
    )
    payload = to_query_response(answer, ConversationContext())
    assert [item.filename for item in payload.citations] == ["studio_access.md"]
    assert [item.dataset_name for item in payload.structured_sources] == ["crew_roster"]
    assert payload.structured_evidence is not None
    assert [item.dataset_name for item in payload.structured_evidence.sources] == ["crew_roster"]
    assert payload.structured_sources[0].version_number == 3


def _catalog(*tables: CatalogTable) -> WorkspaceCatalog:
    return WorkspaceCatalog(tables=tables)


def test_highest_count_reuses_the_prior_roster_when_another_roster_exists():
    roster = _roster("crew_roster")
    other = _roster("people_list")
    register = _branch_register()
    memory = StructuredMemory(
        metric_id="employee_count",
        aggregation="count",
        dataset_name="crew_roster",
        group_by=["department"],
    )
    found = understand_question(
        "How many people are in each department?\nFollow-up: Which department has the highest employee count?",
        _catalog(roster, other, register),
        today=date(2026, 6, 1),
        memory=memory,
    )
    assert found.action == "answer"
    assert found.primary is not None
    assert found.primary.table.dataset_name == "crew_roster"
    assert found.aggregation == "count"
    assert found.extreme == "max"
    assert "department" in found.group_by
    plan = build_plan(found, found.primary)
    assert plan is not None
    assert plan.aggregations[0].function == "count"
    assert plan.aggregations[0].distinct is True


def test_a_complete_highest_count_question_does_not_ask_about_a_stored_column():
    roster = _roster("crew_roster")
    register = _branch_register()
    question = "Which department has the highest employee count?"
    wrapped = "How many people are in each department?\nFollow-up: " + question
    for text in (question, wrapped):
        found = understand_question(text, _catalog(roster, register), today=date(2026, 6, 1))
        assert found.action == "answer", text
        assert found.primary is not None
        assert found.primary.table.dataset_name == "crew_roster"
        assert found.primary.measure_stem != "stored_headcount"
        assert found.aggregation == "count"
        assert found.extreme == "max"


def test_two_rosters_without_context_still_ask_which_source():
    found = understand_question(
        "Which department has the highest employee count?",
        _catalog(_roster("crew_roster"), _roster("people_list"), _branch_register()),
        today=date(2026, 6, 1),
    )
    assert found.action == "clarify"
    assert set(found.options) == {"crew roster", "people list"}
    assert "authoritative headcount source" in (found.message or "").lower()


def test_a_stored_headcount_is_used_only_when_no_roster_exists():
    register = _branch_register()
    found = understand_question(
        "Which department has the highest employee count?",
        _catalog(register),
        today=date(2026, 6, 1),
    )
    assert found.action == "answer"
    assert found.primary is not None
    assert found.primary.table.dataset_name == "branch_register"
    assert found.primary.measure_stem == "stored_headcount"
    assert found.aggregation == "sum"
    plan = build_plan(found, found.primary)
    assert plan is not None
    assert plan.aggregations[0].function == "sum"
    assert plan.aggregations[0].column_id == found.primary.measure.id


def test_an_explicit_planned_headcount_uses_the_stored_column():
    found = understand_question(
        "Which department has the highest planned headcount?",
        _catalog(_roster("crew_roster"), _branch_register()),
        today=date(2026, 6, 1),
    )
    assert found.action == "answer"
    assert found.primary is not None
    assert found.primary.measure_stem == "stored_headcount"
    assert found.primary.table.dataset_name == "branch_register"


def test_tied_highest_counts_name_every_winner():
    roster = _roster("crew_roster")
    found = understand_question(
        "Which department has the highest employee count?",
        _catalog(roster),
        today=date(2026, 6, 1),
    )
    answer, winners, _columns = _ranked(
        found,
        found.primary,
        SimpleNamespace(
            rows=(
                {"department": "Harbor", "record_count": 9},
                {"department": "Delta", "record_count": 9},
                {"department": "Inlet", "record_count": 2},
            )
        ),
        per_period=False,
    )
    assert "Harbor and Delta are tied for the highest employee count at 9" in answer
    assert "Inlet" not in answer
    assert {row["group"] for row in winners} == {"Harbor", "Delta"}
