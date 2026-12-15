"""Normalize document retrieval hits and structured query results into evidence."""

from collections.abc import Sequence

from relay.assistant.schemas import (
    CapabilityFailure,
    DocumentEvidenceBundle,
    EvidencePack,
    OrchestrationResult,
    StructuredEvidenceBundle,
    StructuredSourceRef,
    evidence_item_from_hit,
)
from relay.knowledge.retrieve import RetrievedChunk
from relay.schemas.structured_query import StructuredQueryResponse


def bundle_document_evidence(
    *,
    question: str,
    hits: Sequence[RetrievedChunk],
    evidence: Sequence[RetrievedChunk],
    retrieval_ms: float,
    retrieval_method: str,
    reranked: bool,
    threshold: float,
) -> DocumentEvidenceBundle:
    kept_ids = {item.chunk_id for item in evidence}
    return DocumentEvidenceBundle(
        question=question,
        items=tuple(evidence_item_from_hit(item, kept=True) for item in evidence),
        hits=tuple(evidence_item_from_hit(item, kept=item.chunk_id in kept_ids) for item in hits),
        sources_retrieved=len(evidence),
        retrieval_ms=retrieval_ms,
        retrieval_method=retrieval_method,
        reranked=reranked,
        threshold=threshold,
    )


def normalize_structured_evidence(response: StructuredQueryResponse) -> StructuredEvidenceBundle:
    """Copy structured results with dataset/version/table/column identifiers preserved."""

    sources = tuple(
        StructuredSourceRef(
            dataset_id=item.dataset_id,
            dataset_name=item.dataset_name,
            version_id=item.version_id,
            version_number=item.version_number,
            table_id=item.table_id,
            table_name=item.table_name,
            filename=item.filename,
        )
        for item in response.datasets_used
    )
    return StructuredEvidenceBundle(
        status=response.status,
        interpreted_intent=response.interpreted_intent,
        sources=sources,
        column_ids=tuple(item.column_id for item in response.columns_used),
        columns_used=tuple(response.columns_used),
        applied_filters=tuple(response.applied_filters),
        aggregations=tuple(response.aggregations),
        result_columns=tuple(response.columns),
        rows=tuple(dict(row) for row in response.rows),
        row_count=response.row_count,
        matched_record_count=response.matched_record_count,
        total_row_count=response.total_row_count,
        excluded_record_count=max(
            response.exclusions.total_excluded,
            sum(item.excluded_count for item in response.aggregations),
        ),
        warnings=tuple(response.warnings),
        exclusions=response.exclusions,
        dataset_statuses=tuple(response.dataset_statuses),
        clarification_question=response.clarification_question,
        clarification_options=tuple(response.clarification_options),
        prepared_answer=response.answer if response.deterministic_extreme or response.grounded_answer else None,
        comparison=response.comparison,
        continuity=response.continuity if response.status == "answered" else None,
        query_scope=response.query_scope,
    )


def pack_orchestration_evidence(result: OrchestrationResult) -> EvidencePack:
    structured = (
        normalize_structured_evidence(result.structured_result)
        if result.structured_result is not None
        else None
    )
    missing = _missing_notes(
        result,
        documents=result.document_evidence,
        structured=structured,
        document_error=result.document_error,
        structured_error=result.structured_error,
    )
    intent = result.routing.interpreted_intent
    if structured is not None and structured.interpreted_intent and not intent:
        intent = structured.interpreted_intent
    return EvidencePack(
        question=result.question,
        interpreted_intent=intent,
        route=result.routing.route,
        required_capabilities=result.routing.required_capabilities,
        documents=result.document_evidence,
        structured=structured,
        document_error=result.document_error,
        structured_error=result.structured_error,
        routing_warnings=result.routing.warnings,
        executed_in_parallel=result.executed_in_parallel,
        missing_notes=missing,
    )


def _missing_notes(
    result: OrchestrationResult,
    *,
    documents: DocumentEvidenceBundle | None,
    structured: StructuredEvidenceBundle | None,
    document_error: CapabilityFailure | None,
    structured_error: CapabilityFailure | None,
) -> tuple[str, ...]:
    notes: list[str] = []
    required = set(result.routing.required_capabilities)
    if "documents" in required:
        if document_error is not None:
            notes.append(
                "Document retrieval did not complete, so missing files cannot be treated as proof "
                "that a policy or contract does not exist."
            )
        elif documents is None or not documents.items:
            notes.append(
                "No supporting document passages were retrieved. Absence of a document is not "
                "evidence that a policy or obligation does not exist."
            )
    if "structured_data" in required:
        if structured_error is not None:
            notes.append("Structured records could not be queried for this question.")
        elif structured is None:
            notes.append("No structured dataset result is available.")
        elif structured.status == "no_data":
            notes.append("The required structured dataset has not been uploaded or is not queryable.")
        elif structured.status == "unsupported":
            notes.append("The structured datasets in this workspace cannot answer that part of the question.")
        elif structured.status == "clarification_needed":
            notes.append("Structured querying needs a missing constraint before records can be compared.")
        elif not structured.has_records():
            notes.append("Structured querying returned no matching records for the requested filters.")
    return tuple(notes)
