"""Demo-quality answers: comparable facts, real citations, and short grounded prose."""

from uuid import uuid4

from relay.assistant.conflicts import classify_conflicts
from relay.assistant.consistency import population_discrepancy
from relay.assistant.converse import document_prose
from relay.assistant.presentation import collapse_repeated_passages, wants_detailed_answer
from relay.assistant.schemas import (
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    EvidencePack,
    OrchestrationResult,
    RoutingDecision,
    StructuredEvidenceBundle,
    StructuredSourceRef,
    SynthesisDraft,
)
from relay.assistant.synthesis import compose_assistant_answer
from relay.schemas.structured_query import AggregationDetailView


def _item(excerpt: str, *, marker: int = 1, filename: str = "policy.md", section: str | None = None) -> DocumentEvidenceItem:
    return DocumentEvidenceItem(
        marker=marker,
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename=filename,
        section=section,
        chunk_index=marker - 1,
        excerpt=excerpt,
        similarity=0.8,
    )


def _source() -> StructuredSourceRef:
    return StructuredSourceRef(
        dataset_id=uuid4(),
        dataset_name="employee_directory",
        version_id=uuid4(),
        version_number=4,
        table_id=uuid4(),
        table_name="employees",
        filename="employees.csv",
    )


def _count_bundle(rows: tuple[dict, ...], *, question: str) -> StructuredEvidenceBundle:
    return StructuredEvidenceBundle(
        status="answered",
        interpreted_intent="Employee count",
        sources=(_source(),),
        aggregations=(
            AggregationDetailView(
                alias="record_count",
                label="COUNT(DISTINCT employee_id)",
                function="count",
                table_id=uuid4(),
                table_name="employees",
                column_id=uuid4(),
                column_name="employee_id",
                value=sum(int(row["record_count"]) for row in rows),
            ),
        ),
        rows=rows,
        row_count=len(rows),
        matched_record_count=sum(int(row["record_count"]) for row in rows),
    )


def _pack(question: str, items: tuple[DocumentEvidenceItem, ...], rows: tuple[dict, ...]) -> EvidencePack:
    return EvidencePack(
        question=question,
        route="hybrid",
        documents=DocumentEvidenceBundle(question=question, items=items),
        structured=_count_bundle(rows, question=question),
    )


DEPARTMENTS = (
    {"department": "Engineering", "record_count": 40},
    {"department": "Product", "record_count": 18},
    {"department": "Sales", "record_count": 27},
    {"department": "Finance", "record_count": 15},
    {"department": "People & Culture", "record_count": 12},
    {"department": "Operations", "record_count": 33},
    {"department": "Customer Success", "record_count": 25},
)


def test_policy_and_handbook_are_not_employee_count_discrepancies():
    pack = _pack(
        "How many employees are in each department?",
        (
            _item(
                "Effective date 1 January 2026. First 90 days include a probation review. "
                "Standard is three months unless local contract differs.",
                filename="recruitment_and_onboarding_policy.md",
            ),
            _item(
                "This handbook explains the company-wide baseline for employees in London, Doha, "
                "Singapore and Toronto. Remote work is up to two days per week.",
                filename="employee_handbook.md",
                marker=2,
            ),
        ),
        DEPARTMENTS,
    )
    conflicts = classify_conflicts(pack)
    assert not any(item.classification == "apparent_discrepancy" for item in conflicts)
    assert not any(item.classification == "genuine_contradiction" for item in conflicts)
    assert not any(item.classification == "unresolved_ambiguity" for item in conflicts)
    assert population_discrepancy(pack) is None


def test_planned_headcount_is_not_compared_with_the_directory():
    pack = _pack(
        "What is our total headcount?",
        (
            _item(
                "At the 2026 planning baseline it employs 960 people across London and Doha.",
                filename="company_overview.md",
            ),
        ),
        ({"department": "Company", "record_count": 170},),
    )
    assert not any(item.classification == "apparent_discrepancy" for item in classify_conflicts(pack))


def test_same_population_headcount_disagreement_is_kept():
    pack = _pack(
        "How many employees are in Engineering?",
        (
            _item(
                "Engineering currently employs 40 people.",
                filename="workforce_note.md",
            ),
        ),
        ({"department": "Engineering", "record_count": 42},),
    )
    pack = pack.model_copy(
        update={
            "structured": pack.structured.model_copy(update={"applied_filters": ("department = Engineering",)})
            if pack.structured is not None
            else None
        }
    )
    conflicts = classify_conflicts(pack)
    assert any(item.classification == "genuine_contradiction" for item in conflicts)


def test_budget_versus_spend_discrepancy_is_preserved():
    pack = EvidencePack(
        question="Compare the annual IT budget with Q1 expenditure",
        route="hybrid",
        documents=DocumentEvidenceBundle(
            question="Compare the annual IT budget with Q1 expenditure",
            items=(
                _item("The annual IT budget is QAR 1200000.", filename="budget-policy.md"),
            ),
        ),
        structured=StructuredEvidenceBundle(
            status="answered",
            interpreted_intent="IT expenditure",
            sources=(
                StructuredSourceRef(
                    dataset_id=uuid4(),
                    dataset_name="IT Expenses",
                    version_id=uuid4(),
                    version_number=2,
                    table_id=uuid4(),
                    table_name="expenses",
                ),
            ),
            applied_filters=("quarter = 1",),
            aggregations=(
                AggregationDetailView(
                    alias="total_spend",
                    label="IT expenditure",
                    function="sum",
                    table_id=uuid4(),
                    table_name="expenses",
                    column_id=uuid4(),
                    column_name="amount",
                    value=300000,
                    currency="QAR",
                ),
            ),
            rows=({"total_spend": 300000},),
            matched_record_count=4,
        ),
    )
    assert any(item.classification == "apparent_discrepancy" for item in classify_conflicts(pack))


def test_department_count_answer_keeps_the_total_and_skips_empty_policy_citations():
    rows = DEPARTMENTS
    routing = RoutingDecision(
        route="hybrid",
        required_capabilities=("documents", "structured_data"),
        interpreted_intent="Employee count by department",
    )
    pack_result = OrchestrationResult(
        question="How many employees are in each department?",
        routing=routing,
        document_evidence=DocumentEvidenceBundle(
            question="How many employees are in each department?",
            items=(
                _item("\n\n", filename="recruitment_and_onboarding_policy.md"),
                _item(
                    "Effective date 1 January 2026. Probation review is at 90 days.",
                    filename="employee_handbook.md",
                    marker=2,
                ),
            ),
        ),
    )
    from relay.schemas.structured_query import (
        DatasetSourceRefView,
        ExecutionMetadataView,
        ResultColumnView,
        StructuredQueryResponse,
    )

    source = DatasetSourceRefView(
        dataset_id=uuid4(),
        dataset_name="employee_directory",
        version_id=uuid4(),
        version_number=4,
        table_id=uuid4(),
        table_name="employees",
        filename="employees.csv",
    )
    response = StructuredQueryResponse(
        status="answered",
        question="How many employees are in each department?",
        interpreted_intent="Employee count by department",
        answer="ignored",
        datasets_used=[source],
        columns=[
            ResultColumnView(key="department", label="Department", data_type="string"),
            ResultColumnView(key="record_count", label="Employees", data_type="integer", is_aggregation=True),
        ],
        aggregations=[
            AggregationDetailView(
                alias="record_count",
                label="COUNT(DISTINCT employee_id)",
                function="count",
                table_id=source.table_id,
                table_name="employees",
                column_id=uuid4(),
                column_name="employee_id",
                value=170,
            )
        ],
        rows=list(rows),
        row_count=7,
        matched_record_count=170,
        execution=ExecutionMetadataView(duration_ms=3, statement_timeout_ms=8000, row_limit=50),
    )
    finished = compose_assistant_answer(
        pack_result.model_copy(update={"structured_result": response}),
    )
    assert finished.answer == "There are 170 employees across 7 departments."
    assert finished.citations == ()
    assert finished.structured_sources[0].dataset_name == "employee_directory"
    assert finished.structured_sources[0].version_number == 4
    assert finished.structured_evidence is not None
    assert finished.structured_evidence.rows[0]["record_count"] == 40
    assert sum(int(row["record_count"]) for row in finished.structured_evidence.rows) == 170
    assert not any(item.classification == "apparent_discrepancy" for item in finished.conflicts)
    assert "recruitment_and_onboarding_policy" not in finished.answer
    assert "employee_handbook" not in finished.answer


class _Scripted:
    def __init__(self, draft: SynthesisDraft) -> None:
        self._draft = draft

    def synthesize(self, pack, conflicts):
        return self._draft


def test_mixed_evidence_keeps_document_and_dataset_provenance():
    from relay.schemas.structured_query import DatasetSourceRefView, ExecutionMetadataView, StructuredQueryResponse

    document = _item(
        "Employees receive 22 days of annual leave.",
        filename="leave_and_time_off_policy.md",
        section="Annual leave",
    )
    empty = _item("\n| --- |", filename="empty.md", marker=2)
    source = DatasetSourceRefView(
        dataset_id=uuid4(),
        dataset_name="Expenses",
        version_id=uuid4(),
        version_number=3,
        table_id=uuid4(),
        table_name="expenses",
        filename="expenses.xlsx",
    )
    response = StructuredQueryResponse(
        status="answered",
        question="What annual leave do employees receive, and what did engineering spend?",
        interpreted_intent="Leave and spend",
        answer="ignored",
        datasets_used=[source],
        aggregations=[
            AggregationDetailView(
                alias="total_spend",
                label="Engineering expenditure",
                function="sum",
                table_id=source.table_id,
                table_name="expenses",
                column_id=uuid4(),
                column_name="amount",
                value=2000,
                currency="QAR",
            )
        ],
        rows=[{"department": "Engineering", "total_spend": 2000}],
        row_count=1,
        matched_record_count=4,
        execution=ExecutionMetadataView(duration_ms=3, statement_timeout_ms=8000, row_limit=50),
    )
    answer = compose_assistant_answer(
        OrchestrationResult(
            question="What annual leave do employees receive, and what did engineering spend?",
            routing=RoutingDecision(
                route="hybrid",
                required_capabilities=("documents", "structured_data"),
                interpreted_intent="Leave and spend",
            ),
            document_evidence=DocumentEvidenceBundle(
                question="What annual leave do employees receive, and what did engineering spend?",
                items=(document, empty),
            ),
            structured_result=response,
        ),
        synthesizer=_Scripted(
            SynthesisDraft(
                status="answered",
                answer="Employees receive 22 days of annual leave [1]. Expenses version 3 records QAR 2000 for Engineering.",
                used_document_markers=[1, 2],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    )
    assert any(item.filename == "leave_and_time_off_policy.md" for item in answer.citations)
    assert all(item.filename != "empty.md" for item in answer.citations)
    assert answer.citations[0].excerpt == "Employees receive 22 days of annual leave."
    assert answer.structured_sources[0].dataset_name == "Expenses"
    assert answer.structured_sources[0].version_number == 3
    assert "22 days" in answer.answer
    assert "2000" in answer.answer


def test_repeated_leave_chunks_keep_one_heading_and_the_full_passage():
    shorter = (
        "## 2. Leave entitlement matrix\n"
        "Annual leave is 25 working days per full year, pro-rated."
    )
    longer = (
        "## 2. Leave entitlement matrix\n"
        "Annual leave is 25 working days per full year, pro-rated. "
        "Carry-forward is limited to 5 days unless local law requires otherwise."
    )
    question = "What is annual leave?"
    items = (
        _item(shorter, filename="leave_and_time_off_policy.md", section="2. Leave entitlement matrix"),
        _item(longer, filename="leave_and_time_off_policy.md", section="2. Leave entitlement matrix", marker=2),
    )
    prose = document_prose(
        EvidencePack(
            question=question,
            route="documents",
            documents=DocumentEvidenceBundle(question=question, items=items),
        ),
        (),
    )
    collapsed = collapse_repeated_passages(prose)
    assert collapsed.lower().count("leave entitlement matrix") == 1
    assert "25 working days per full year, pro-rated" in collapsed
    assert "unless local law requires otherwise" in collapsed
    answer = compose_assistant_answer(
        OrchestrationResult(
            question=question,
            routing=RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="Leave"),
            document_evidence=DocumentEvidenceBundle(question=question, items=items),
        )
    )
    assert answer.answer.lower().count("leave entitlement matrix") == 1
    assert "unless local law" in answer.answer
    assert len(answer.citations) == 1
    assert answer.citations[0].excerpt == longer


def test_ordinary_document_answer_stays_short_and_detail_keeps_the_rest():
    excerpt = " ".join(
        (
            "Annual leave is 25 working days per full year, pro-rated.",
            "Sick leave is up to 10 company-paid working days.",
            "Leave requests need manager approval.",
            "Unpaid leave is reviewed case by case.",
            "Leave during probation still accrues unless local law differs.",
            "Leave balances are recorded in the HR portal.",
        )
    )
    item = _item(excerpt, filename="leave_and_time_off_policy.md", section="Leave")

    def rendered(question: str) -> str:
        return document_prose(
            EvidencePack(
                question=question,
                route="documents",
                documents=DocumentEvidenceBundle(question=question, items=(item,)),
            ),
            (),
        )

    ordinary = rendered("What is our leave policy?")
    detailed = rendered("Explain the leave policy in detail")
    assert "25 working days" in ordinary
    assert "unless local law differs" in ordinary
    assert "HR portal" not in ordinary
    assert "HR portal" in detailed
    assert "25 working days" in detailed
    assert wants_detailed_answer("Explain the leave policy in detail")
    assert not wants_detailed_answer("What is our leave policy?")


def test_detailed_request_does_not_collapse_a_grouped_count_into_one_total():
    routing = RoutingDecision(
        route="structured_data",
        required_capabilities=("structured_data",),
        interpreted_intent="Employee count by department",
    )
    from relay.schemas.structured_query import DatasetSourceRefView, ExecutionMetadataView, StructuredQueryResponse

    source = DatasetSourceRefView(
        dataset_id=uuid4(),
        dataset_name="employee_directory",
        version_id=uuid4(),
        version_number=4,
        table_id=uuid4(),
        table_name="employees",
        filename="employees.csv",
    )
    response = StructuredQueryResponse(
        status="answered",
        question="Give a full breakdown of employees by department",
        interpreted_intent="Employee count by department",
        answer="Engineering: 40; Product: 18. Source: employee_directory version 4.",
        datasets_used=[source],
        aggregations=[
            AggregationDetailView(
                alias="record_count",
                label="COUNT(DISTINCT employee_id)",
                function="count",
                table_id=source.table_id,
                table_name="employees",
                column_id=uuid4(),
                column_name="employee_id",
                value=58,
            )
        ],
        rows=[{"department": "Engineering", "record_count": 40}, {"department": "Product", "record_count": 18}],
        row_count=2,
        matched_record_count=58,
        grounded_answer=True,
        execution=ExecutionMetadataView(duration_ms=2, statement_timeout_ms=8000, row_limit=50),
    )
    answer = compose_assistant_answer(
        OrchestrationResult(
            question="Give a full breakdown of employees by department",
            routing=routing,
            structured_result=response,
        )
    )
    assert "Engineering: 40" in answer.answer
    assert answer.citations == ()
    assert answer.structured_sources[0].version_number == 4
