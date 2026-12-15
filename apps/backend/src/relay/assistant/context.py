"""Client-carried follow-up context. Identifiers are never treated as authorization."""

from __future__ import annotations

import re
from uuid import UUID

from relay.assistant.schemas import (
    AssistantAnswer,
    ConversationContext,
    RoutingCatalog,
)
from relay.structured.query.continuity import clean_memory
from relay.structured.query.plan import DateOrder

_FOLLOW_UP_START = re.compile(
    r"^(and |also |then |now )?(what about|how about|break (that|it) down|same for|"
    r"which (quarter|month|department|one)|the (highest|lowest)|compare that|"
    r"for (q[1-4]|20\d{2})|by (quarter|month|department|currency))\b",
    re.IGNORECASE,
)


def resolve_conversation_context(
    incoming: ConversationContext | None,
    catalog: RoutingCatalog,
) -> ConversationContext | None:
    """Keep only catalog-valid, queryable identifiers from the client payload."""

    if incoming is None:
        return None
    ready_docs = catalog.ready_document_ids()
    queryable = catalog.queryable_dataset_ids()
    documents = [item for item in incoming.candidate_document_ids if item in ready_docs]
    datasets = [item for item in incoming.candidate_dataset_ids if item in queryable]
    original = (incoming.original_question or "").strip() or None
    intent = (incoming.interpreted_intent or "").strip() or None
    pending = (incoming.pending_clarification or "").strip() or None
    options = [item.strip() for item in incoming.pending_options if item and item.strip()]
    filters = [item.strip() for item in incoming.applied_filters if item and item.strip()]
    return ConversationContext(
        original_question=original,
        interpreted_intent=intent,
        last_route=incoming.last_route,
        last_status=incoming.last_status,
        candidate_document_ids=documents,
        candidate_dataset_ids=datasets,
        applied_filters=filters,
        date_order=incoming.date_order,
        pending_clarification=pending,
        pending_options=options,
        structured_memory=clean_memory(incoming.structured_memory),
    )


def expand_question(question: str, context: ConversationContext | None) -> str:
    cleaned = question.strip()
    if context is None:
        return cleaned
    original = (context.original_question or "").strip()
    if context.pending_clarification and original:
        return f"{original}\nUser clarification: {cleaned}"
    if original and is_follow_up(cleaned, original):
        parts = [original]
        if context.interpreted_intent:
            parts.append(f"Previous intent: {context.interpreted_intent}")
        if context.applied_filters:
            parts.append("Previous filters: " + "; ".join(context.applied_filters))
        parts.append(f"Follow-up: {cleaned}")
        return "\n".join(parts)
    return cleaned


def is_follow_up(question: str, original: str) -> bool:
    current = question.strip()
    prior = original.strip()
    if not current or not prior:
        return False
    if current.lower() == prior.lower():
        return False
    if _FOLLOW_UP_START.search(current):
        return True
    words = current.split()
    if len(words) <= 12:
        return True
    head = " ".join(words[:6]).lower()
    return any(token in head.split() for token in ("that", "those", "it", "them"))


def infer_date_order(question: str, context: ConversationContext | None) -> DateOrder | None:
    lowered = question.lower()
    if "mm/dd" in lowered or "month-first" in lowered:
        return "mdy"
    if "dd/mm" in lowered or "day-first" in lowered:
        return "dmy"
    if context is not None:
        return context.date_order
    return None


def conversation_context_from_answer(
    answer: AssistantAnswer,
    *,
    user_question: str,
    previous: ConversationContext | None = None,
    followed_up: bool = False,
) -> ConversationContext:
    structured = answer.structured_evidence
    document_ids = list(
        dict.fromkeys(
            [
                *(item.document_id for item in answer.citations),
                *(
                    item.document_id
                    for item in (answer.document_evidence.items if answer.document_evidence is not None else ())
                ),
            ]
        )
    )
    dataset_ids = list(dict.fromkeys(item.dataset_id for item in answer.structured_sources))
    filters = list(structured.applied_filters) if structured is not None else []
    pending, options = clarification_fields(answer)
    keep_original = bool(
        previous
        and previous.original_question
        and (followed_up or pending or previous.pending_clarification)
    )
    original = previous.original_question if keep_original else user_question.strip()
    date_order = previous.date_order if previous is not None else None
    date_order = infer_date_order(user_question, ConversationContext(date_order=date_order))
    memory = None
    if structured is not None and structured.continuity is not None and answer.status == "answered":
        memory = clean_memory(structured.continuity)
    elif previous is not None and answer.status != "answered":
        memory = previous.structured_memory
    return ConversationContext(
        original_question=original or user_question.strip(),
        interpreted_intent=answer.interpreted_intent,
        last_route=answer.route,
        last_status=answer.status,
        candidate_document_ids=document_ids,
        candidate_dataset_ids=dataset_ids,
        applied_filters=filters,
        date_order=date_order,
        pending_clarification=pending,
        pending_options=list(options),
        structured_memory=memory,
    )


def clarification_fields(answer: AssistantAnswer) -> tuple[str | None, tuple[str, ...]]:
    if answer.routing is not None and answer.routing.clarification_question:
        return answer.routing.clarification_question, answer.routing.clarification_options
    structured = answer.structured_evidence
    if structured is not None and structured.clarification_question:
        return structured.clarification_question, structured.clarification_options
    if answer.status == "clarification_needed":
        return answer.answer, ()
    return None, ()


def accepted_document_ids(context: ConversationContext | None) -> tuple[UUID, ...]:
    if context is None:
        return ()
    return tuple(context.candidate_document_ids)


def accepted_dataset_ids(context: ConversationContext | None) -> tuple[UUID, ...]:
    if context is None:
        return ()
    return tuple(context.candidate_dataset_ids)
