"""Deterministic validation of model routing output against workspace catalogs."""

from uuid import UUID

from pydantic import ValidationError

from relay.assistant.errors import AssistantError
from relay.assistant.schemas import (
    CapabilityKind,
    RouteKind,
    RoutingCatalog,
    RoutingDecision,
    RoutingDraft,
)

_DOCUMENTS: CapabilityKind = "documents"
_STRUCTURED: CapabilityKind = "structured_data"


def parse_routing_draft(payload: object) -> RoutingDraft:
    try:
        return RoutingDraft.model_validate(payload)
    except ValidationError as exc:
        raise AssistantError(
            "invalid_model_output",
            "The assistant returned an invalid routing decision.",
            status_code=502,
        ) from exc


def validate_routing_decision(draft: RoutingDraft, catalog: RoutingCatalog) -> RoutingDecision:
    """Drop invented IDs and degrade routes when a required catalog is empty."""

    document_ids, dropped_documents = _accepted_ids(draft.candidate_document_ids, catalog.ready_document_ids())
    dataset_ids, dropped_datasets = _accepted_ids(draft.candidate_dataset_ids, catalog.known_dataset_ids())
    warnings: list[str] = []
    if dropped_documents:
        warnings.append("Ignored document ids that are not ready in this workspace.")
    if dropped_datasets:
        warnings.append("Ignored dataset ids that are not in this workspace catalog.")

    route = draft.route
    intent = (draft.interpreted_intent or "").strip() or None
    reason = (draft.reasoning_summary or "").strip()
    clarify = (draft.clarification_question or "").strip() or None
    options = tuple(item.strip() for item in draft.clarification_options if item and item.strip())

    has_docs = catalog.has_ready_documents()
    has_data = catalog.has_queryable_datasets() or bool(catalog.datasets)

    if route == "clarification":
        if not clarify:
            return RoutingDecision(
                route="unsupported",
                interpreted_intent=intent,
                required_capabilities=(),
                reasoning_summary=reason or "A clarification was requested without a question.",
                dropped_document_ids=dropped_documents,
                dropped_dataset_ids=dropped_datasets,
                warnings=tuple(warnings),
            )
        return RoutingDecision(
            route="clarification",
            interpreted_intent=intent,
            required_capabilities=(),
            candidate_document_ids=document_ids,
            candidate_dataset_ids=dataset_ids,
            clarification_question=clarify,
            clarification_options=options,
            reasoning_summary=reason,
            dropped_document_ids=dropped_documents,
            dropped_dataset_ids=dropped_datasets,
            warnings=tuple(warnings),
        )

    if route == "unsupported":
        return RoutingDecision(
            route="unsupported",
            interpreted_intent=intent,
            required_capabilities=(),
            reasoning_summary=reason or "The available knowledge sources cannot answer that question.",
            dropped_document_ids=dropped_documents,
            dropped_dataset_ids=dropped_datasets,
            warnings=tuple(warnings),
        )

    if route == "documents":
        if not has_docs:
            return RoutingDecision(
                route="unsupported",
                interpreted_intent=intent,
                required_capabilities=(),
                reasoning_summary=reason or "No ready documents are available in this workspace.",
                dropped_document_ids=dropped_documents,
                dropped_dataset_ids=dropped_datasets,
                warnings=tuple(warnings),
            )
        return _decision(
            "documents",
            (_DOCUMENTS,),
            intent,
            document_ids,
            (),
            reason,
            dropped_documents,
            dropped_datasets,
            warnings,
        )

    if route == "structured_data":
        return _decision(
            "structured_data",
            (_STRUCTURED,),
            intent,
            (),
            dataset_ids,
            reason,
            dropped_documents,
            dropped_datasets,
            warnings,
        )

    # hybrid
    capabilities: list[CapabilityKind] = []
    if has_docs:
        capabilities.append(_DOCUMENTS)
    else:
        warnings.append("Document retrieval was skipped because no ready documents are available.")
        document_ids = ()
    if has_data:
        capabilities.append(_STRUCTURED)
    else:
        warnings.append("Structured querying was skipped because no structured datasets are available.")
        dataset_ids = ()

    if capabilities == [_DOCUMENTS, _STRUCTURED]:
        degraded: RouteKind = "hybrid"
    elif capabilities == [_DOCUMENTS]:
        degraded = "documents"
        warnings.append("Hybrid routing was reduced to documents.")
    elif capabilities == [_STRUCTURED]:
        degraded = "structured_data"
        warnings.append("Hybrid routing was reduced to structured data.")
    else:
        return RoutingDecision(
            route="unsupported",
            interpreted_intent=intent,
            required_capabilities=(),
            reasoning_summary=reason or "Neither document knowledge nor structured datasets are available.",
            dropped_document_ids=dropped_documents,
            dropped_dataset_ids=dropped_datasets,
            warnings=tuple(warnings),
        )

    return _decision(
        degraded,
        tuple(capabilities),
        intent,
        document_ids if _DOCUMENTS in capabilities else (),
        dataset_ids if _STRUCTURED in capabilities else (),
        reason,
        dropped_documents,
        dropped_datasets,
        warnings,
    )


def _decision(
    route: RouteKind,
    capabilities: tuple[CapabilityKind, ...],
    intent: str | None,
    document_ids: tuple[UUID, ...],
    dataset_ids: tuple[UUID, ...],
    reason: str,
    dropped_documents: tuple[str, ...],
    dropped_datasets: tuple[str, ...],
    warnings: list[str],
) -> RoutingDecision:
    return RoutingDecision(
        route=route,
        interpreted_intent=intent,
        required_capabilities=capabilities,
        candidate_document_ids=document_ids,
        candidate_dataset_ids=dataset_ids,
        reasoning_summary=reason,
        dropped_document_ids=dropped_documents,
        dropped_dataset_ids=dropped_datasets,
        warnings=tuple(warnings),
    )


def _accepted_ids(raw: list[str], allowed: set[UUID]) -> tuple[tuple[UUID, ...], tuple[str, ...]]:
    kept: list[UUID] = []
    dropped: list[str] = []
    seen: set[UUID] = set()
    for item in raw:
        token = str(item).strip()
        if not token:
            continue
        parsed = _parse_uuid(token)
        if parsed is None or parsed not in allowed:
            dropped.append(token)
            continue
        if parsed in seen:
            continue
        seen.add(parsed)
        kept.append(parsed)
    return tuple(kept), tuple(dropped)


def _parse_uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except (ValueError, TypeError, AttributeError):
        return None
