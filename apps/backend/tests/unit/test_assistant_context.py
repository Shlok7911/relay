"""Client-carried conversation context is catalog-bound and follow-up safe."""

from uuid import uuid4

from relay.assistant.context import (
    conversation_context_from_answer,
    expand_question,
    infer_date_order,
    is_follow_up,
    resolve_conversation_context,
)
from relay.assistant.schemas import (
    AssistantAnswer,
    ConversationContext,
    DocumentKnowledgeRef,
    RoutingCatalog,
    RoutingDecision,
    StructuredDatasetRef,
)


def _catalog(doc_id=None, dataset_id=None, availability="queryable"):
    documents = ()
    datasets = ()
    if doc_id is not None:
        documents = (
            DocumentKnowledgeRef(
                document_id=doc_id,
                filename="policy.md",
                status="ready",
                content_type="text/markdown",
                chunk_count=2,
            ),
        )
    if dataset_id is not None:
        datasets = (
            StructuredDatasetRef(
                dataset_id=dataset_id,
                dataset_name="Expenses",
                availability=availability,
                reason="ready" if availability == "queryable" else "failed",
            ),
        )
    return RoutingCatalog(documents=documents, datasets=datasets)


def test_resolve_drops_foreign_and_failed_dataset_ids():
    local_doc = uuid4()
    local_data = uuid4()
    foreign = uuid4()
    failed = uuid4()
    catalog = RoutingCatalog(
        documents=(
            DocumentKnowledgeRef(
                document_id=local_doc,
                filename="policy.md",
                status="ready",
                content_type="text/markdown",
                chunk_count=1,
            ),
        ),
        datasets=(
            StructuredDatasetRef(
                dataset_id=local_data,
                dataset_name="Expenses",
                availability="queryable",
                reason="ready",
            ),
            StructuredDatasetRef(
                dataset_id=failed,
                dataset_name="Broken",
                availability="failed",
                reason="failed validation",
            ),
        ),
    )
    resolved = resolve_conversation_context(
        ConversationContext(
            original_question="What was engineering spend in 2025?",
            candidate_document_ids=[local_doc, foreign],
            candidate_dataset_ids=[local_data, foreign, failed],
        ),
        catalog,
    )
    assert resolved is not None
    assert resolved.candidate_document_ids == [local_doc]
    assert resolved.candidate_dataset_ids == [local_data]


def test_follow_up_preserves_original_question_and_date_order():
    original = "What was the total engineering expenditure in 2025?"
    follow = "Break that down by quarter."
    assert is_follow_up(follow, original)
    expanded = expand_question(
        follow,
        ConversationContext(
            original_question=original,
            interpreted_intent="Sum engineering expenditure in 2025",
            applied_filters=["department = Engineering"],
            date_order="dmy",
        ),
    )
    assert original in expanded
    assert "Follow-up: Break that down by quarter." in expanded
    assert infer_date_order(follow, ConversationContext(date_order="dmy")) == "dmy"
    assert infer_date_order("Use MM/DD/YYYY", None) == "mdy"


def test_clarification_keeps_original_intent():
    expanded = expand_question(
        "Filter to QAR",
        ConversationContext(
            original_question="What was total spend?",
            pending_clarification="Which currency should be used?",
        ),
    )
    assert expanded.startswith("What was total spend?")
    assert "User clarification: Filter to QAR" in expanded


def test_conversation_context_from_answer_keeps_original_on_follow_up():
    answer = AssistantAnswer(
        status="answered",
        question="expanded",
        interpreted_intent="Quarterly engineering spend",
        answer="Q1 was highest.",
        route="structured_data",
        routing=RoutingDecision(route="structured_data", required_capabilities=("structured_data",)),
    )
    previous = ConversationContext(original_question="What was the total engineering expenditure in 2025?")
    built = conversation_context_from_answer(
        answer,
        user_question="Which quarter had the highest spending?",
        previous=previous,
        followed_up=True,
    )
    assert built.original_question == previous.original_question
    assert built.last_route == "structured_data"
