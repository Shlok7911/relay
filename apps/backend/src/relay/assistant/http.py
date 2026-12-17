"""Map Stage 3 answers onto the unified HTTP response without dropping provenance."""

from relay.assistant.context import clarification_fields
from relay.assistant.presentation import citation_is_present, source_is_present, strip_empty_sections
from relay.assistant.schemas import AssistantAnswer, ConversationContext
from relay.schemas.assistant_query import AssistantQueryResponse


def to_query_response(answer: AssistantAnswer, context: ConversationContext) -> AssistantQueryResponse:
    structured = answer.structured_evidence
    citations = [
        item for item in answer.citations if citation_is_present(item.filename, item.excerpt)
    ]
    structured_sources = [
        item for item in answer.structured_sources if source_is_present(item.dataset_name, item.dataset_id)
    ]
    documents = _present_documents(answer.document_evidence)
    if structured is not None:
        present = tuple(
            item for item in structured.sources if source_is_present(item.dataset_name, item.dataset_id)
        )
        if present != structured.sources:
            structured = structured.model_copy(update={"sources": present})
    clarify, options = clarification_fields(answer)
    sources = _sources_used(citations, structured_sources)
    return AssistantQueryResponse(
        status=answer.status,
        question=answer.question,
        interpreted_intent=answer.interpreted_intent,
        answer=strip_empty_sections(answer.answer),
        route=answer.route,
        routing=answer.routing,
        citations=citations,
        structured_sources=structured_sources,
        document_evidence=documents,
        structured_evidence=structured,
        conflicts=list(answer.conflicts),
        inferences=list(answer.inferences),
        limitations=list(answer.limitations),
        warnings=list(answer.warnings),
        missing_evidence=list(answer.missing_evidence),
        document_error=answer.document_error,
        structured_error=answer.structured_error,
        clarification_question=clarify,
        clarification_options=list(options),
        applied_filters=list(structured.applied_filters) if structured is not None else [],
        aggregations=list(structured.aggregations) if structured is not None else [],
        matched_record_count=structured.matched_record_count if structured is not None else 0,
        excluded_record_count=structured.excluded_record_count if structured is not None else 0,
        used_fallback=answer.used_fallback,
        dropped_claims=answer.dropped_claims,
        suggested_questions=list(answer.suggested_questions),
        conversation_context=context,
        sources_used=sources,
        provenance=_provenance(answer),
        execution=answer.execution,
    )


def _present_documents(bundle):
    """Drop retrieval rows that cannot be shown as a source card."""

    if bundle is None:
        return None
    items = tuple(item for item in bundle.items if citation_is_present(item.filename, item.excerpt))
    hits = tuple(item for item in bundle.hits if citation_is_present(item.filename, item.excerpt))
    if items == bundle.items and hits == bundle.hits:
        return bundle
    return bundle.model_copy(update={"items": items, "hits": hits})


def _sources_used(citations, structured_sources) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for citation in citations:
        if citation.filename not in seen:
            seen.add(citation.filename)
            names.append(citation.filename)
    for source in structured_sources:
        label = source.provenance_label
        if label not in seen:
            seen.add(label)
            names.append(label)
    return names


def _provenance(answer: AssistantAnswer) -> dict:
    documents = answer.document_evidence
    structured = answer.structured_evidence
    payload: dict = {
        "route": answer.route,
        "required_capabilities": list(answer.routing.required_capabilities) if answer.routing is not None else [],
        "used_fallback": answer.used_fallback,
        "dropped_claims": answer.dropped_claims,
    }
    if documents is not None:
        payload["document_retrieval"] = {
            "sources_retrieved": documents.sources_retrieved,
            "retrieval_ms": documents.retrieval_ms,
            "retrieval_method": documents.retrieval_method,
            "reranked": documents.reranked,
            "threshold": documents.threshold,
        }
    if structured is not None:
        payload["structured_query"] = {
            "status": structured.status,
            "row_count": structured.row_count,
            "matched_record_count": structured.matched_record_count,
            "excluded_record_count": structured.excluded_record_count,
            "total_row_count": structured.total_row_count,
        }
    if answer.document_error is not None:
        payload["document_error"] = {
            "code": answer.document_error.code,
            "message": answer.document_error.message,
        }
    if answer.structured_error is not None:
        payload["structured_error"] = {
            "code": answer.structured_error.code,
            "message": answer.structured_error.message,
        }
    if answer.execution is not None:
        payload["graph"] = {
            "branch": answer.execution.branch,
            "nodes": list(answer.execution.nodes),
            "retry_count": answer.execution.retry_count,
            "duration_ms": answer.execution.duration_ms,
            "validation_status": answer.execution.validation_status,
            "continuity": answer.execution.continuity,
            "abstention_reason": answer.execution.abstention_reason,
            "error_codes": list(answer.execution.error_codes),
        }
    return payload
