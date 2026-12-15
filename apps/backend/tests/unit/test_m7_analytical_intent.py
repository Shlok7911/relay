"""M7: a clarification changes one dimension and keeps the original metric."""

from datetime import date
from uuid import uuid4

from relay.assistant.consistency import population_discrepancy
from relay.assistant.context import prepare_turn
from relay.assistant.entities import role_identity_answer
from relay.assistant.intent import infer_analytical_intent
from relay.assistant.presentation import strip_empty_sections
from relay.assistant.schemas import (
    ConversationContext,
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    EvidencePack,
    StructuredEvidenceBundle,
)
from relay.schemas.structured_query import AggregationDetailView
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.intelligence import build_plan, understand_question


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
        duplicate_count=0,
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


def _people_catalog():
    directory = _table(
        "employee_directory",
        [
            ("employee_id", "string", None),
            ("department", "string", "department"),
            ("job_level", "string", None),
            ("employee_name", "string", None),
        ],
        "employees",
    )
    bands = _table(
        "compensation_bands",
        [
            ("employee_id", "string", None),
            ("department", "string", "department"),
            ("job_level", "string", None),
            ("employee_name", "string", None),
        ],
        "employees",
    )
    return WorkspaceCatalog(tables=(directory, bands)), directory, bands


def _count_column(plan):
    return plan.aggregations[0]


def test_job_level_clarification_counts_the_named_attribute():
    catalog, directory, bands = _people_catalog()
    asked = understand_question("How many job levels are there?", catalog, today=date(2026, 12, 16))
    assert asked.action == "clarify"
    assert asked.metric_id == "attribute_count"
    assert set(asked.options) == {"employee_directory", "compensation_bands"}
    assert "job_level" in (asked.message or "")

    for dataset, table in (("employee_directory", directory), ("compensation_bands", bands)):
        resolved = understand_question(
            f"How many job levels are there?\nUser clarification: {dataset}",
            catalog,
            today=date(2026, 12, 16),
        )
        assert resolved.action == "answer"
        assert resolved.primary.table.id == table.id
        plan = build_plan(resolved, resolved.primary)
        aggregation = _count_column(plan)
        assert aggregation.function == "count"
        assert aggregation.distinct is True
        assert aggregation.column_id == next(column.id for column in table.columns if column.source_name == "job_level")
        assert aggregation.column_id != next(column.id for column in table.columns if column.source_name == "employee_id")


def test_employee_clarification_keeps_the_employee_count_and_grouping():
    catalog, directory, _bands = _people_catalog()
    counted = understand_question(
        "How many employees are there?\nUser clarification: employee_directory",
        catalog,
        today=date(2026, 12, 16),
    )
    assert counted.action == "answer"
    assert counted.metric_id == "employee_count"
    assert counted.primary.table.id == directory.id
    plan = build_plan(counted, counted.primary)
    aggregation = _count_column(plan)
    assert aggregation.distinct is True
    assert aggregation.column_id == next(column.id for column in directory.columns if column.source_name == "employee_id")

    grouped = understand_question(
        "How many employees are in each department?\nUser clarification: employee_directory",
        catalog,
        today=date(2026, 12, 16),
    )
    assert grouped.metric_id == "employee_count"
    assert "department" in grouped.group_by
    grouped_plan = build_plan(grouped, grouped.primary)
    assert any(item.alias == "department" for item in grouped_plan.select)
    assert grouped_plan.aggregations[0].column_id == next(
        column.id for column in directory.columns if column.source_name == "employee_id"
    )


def test_dataset_reply_does_not_reuse_a_previous_metric():
    context = ConversationContext(
        original_question="How many job levels are there?",
        interpreted_intent="Employee count",
        pending_clarification="Which dataset should be used to count job levels?",
        pending_options=["employee_directory", "compensation_bands"],
        structured_memory=StructuredMemory(
            metric_id="employee_count",
            aggregation="count",
            dataset_name="employee_directory",
        ),
        clarification_dimension="dataset",
    )
    scope = prepare_turn("employee_directory", context, today=date(2026, 12, 16))
    assert scope.kind == "clarification"
    assert scope.use_memory is False
    assert scope.retrieval_question == "How many job levels are there?\nUser clarification: employee_directory"
    assert "Follow-up:" not in scope.retrieval_question
    intent = infer_analytical_intent(
        "How many job levels are there?",
        context.pending_clarification,
        context.pending_options,
    )
    assert intent is not None
    assert intent.clarification_dimension == "dataset"
    assert intent.attribute == "job levels"
    assert intent.aggregation == "count_distinct"
    assert intent.metric_id is None


def test_population_discrepancy_does_not_invent_a_cause():
    pack = EvidencePack(
        question="How many people do we employ?",
        route="hybrid",
        documents=DocumentEvidenceBundle(
            question="How many people do we employ?",
            items=(
                DocumentEvidenceItem(
                    marker=1,
                    document_id=uuid4(),
                    chunk_id=uuid4(),
                    filename="company_overview.md",
                    chunk_index=0,
                    excerpt=(
                        "At the 2026 planning baseline it employs 960 people across London, Doha, "
                        "Singapore and Toronto."
                    ),
                    similarity=0.8,
                ),
            ),
        ),
        structured=StructuredEvidenceBundle(
            status="answered",
            sources=(),
            aggregations=(
                AggregationDetailView(
                    alias="record_count",
                    label="COUNT(DISTINCT employee_id)",
                    function="count",
                    table_id=uuid4(),
                    table_name="employee_directory",
                    column_id=uuid4(),
                    column_name="employee_id",
                    value=170,
                ),
            ),
            rows=({"record_count": 170},),
        ),
    )
    text = population_discrepancy(pack)
    assert text is not None
    assert "170" in text
    assert "960" in text
    assert "planning baseline" in text
    assert "company_overview.md" in text
    assert "do not establish why" in text
    assert "partial" not in text.lower()
    assert "added" not in text.lower()


def test_department_headcount_table_is_not_added_to_the_directory():
    excerpt = (
        "| Department | Cost centre | Head | Business unit | Headcount |\n"
        "| Engineering | CC-100 | Maya Chen | Technology | 310 |\n"
        "| Product | CC-200 | Daniel Okafor | Technology | 105 |\n"
        "| Sales | CC-300 | Sofia Martinez | Commercial | 170 |"
    )
    pack = EvidencePack(
        question="How many employees are there?",
        route="hybrid",
        documents=DocumentEvidenceBundle(
            question="How many employees are there?",
            items=(
                DocumentEvidenceItem(
                    marker=1,
                    document_id=uuid4(),
                    chunk_id=uuid4(),
                    filename="company_overview.md",
                    chunk_index=1,
                    excerpt=excerpt,
                    similarity=0.7,
                ),
            ),
        ),
        structured=StructuredEvidenceBundle(
            status="answered",
            sources=(),
            aggregations=(
                AggregationDetailView(
                    alias="record_count",
                    label="COUNT(DISTINCT employee_id)",
                    function="count",
                    table_id=uuid4(),
                    table_name="employee_directory",
                    column_id=uuid4(),
                    column_name="employee_id",
                    value=170,
                ),
            ),
            rows=({"record_count": 170},),
        ),
    )
    text = population_discrepancy(pack)
    assert text is not None
    assert "170" in text
    assert "Engineering 310" in text
    assert "960" not in text
    assert "same population" in text


def test_ceo_email_is_not_inferred_from_a_role_label():
    from relay.assistant.entities import executive_contact_gap

    pack = EvidencePack(
        question="What is the CEO's email?",
        route="unsupported",
        documents=DocumentEvidenceBundle(
            question="What is the CEO's email?",
            items=(
                DocumentEvidenceItem(
                    marker=1,
                    document_id=uuid4(),
                    chunk_id=uuid4(),
                    filename="document_control.md",
                    chunk_index=0,
                    excerpt="Owner: CEO Office. The CEO is the ultimate executive approver.",
                    similarity=0.4,
                ),
            ),
        ),
    )
    text = executive_contact_gap(pack.question, pack)
    assert text is not None
    assert "email" in text.lower()
    assert "@" not in text
    assert "CEO Office" not in text


def test_ceo_office_is_not_the_ceo():
    pack = EvidencePack(
        question="Who's the CEO?",
        route="hybrid",
        documents=DocumentEvidenceBundle(
            question="Who's the CEO?",
            items=(
                DocumentEvidenceItem(
                    marker=1,
                    document_id=uuid4(),
                    chunk_id=uuid4(),
                    filename="policy.md",
                    section="Document control",
                    chunk_index=0,
                    excerpt="Document owner: CEO Office. The CEO is the ultimate executive approver.",
                    similarity=0.7,
                ),
            ),
        ),
        structured=StructuredEvidenceBundle(status="unsupported"),
    )
    text = role_identity_answer("Who's the CEO?", pack)
    assert text is not None
    assert "CEO Office" not in text
    assert "establish the name of the current CEO" in text
    assert "not that person's name" in text


def test_empty_response_sections_are_removed():
    text = strip_empty_sections(
        "Annual leave is 22 days.\n\nDocument sources\n- \n- \n- \n- \n\nHow this was calculated\n- \n"
    )
    assert text == "Annual leave is 22 days."
    assert "- " not in text
