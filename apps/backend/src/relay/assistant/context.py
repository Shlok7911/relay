"""Client-carried follow-up context. Identifiers are never treated as authorization."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import UUID

from relay.assistant.entities import (
    entity_subject,
    established_person,
    is_profile_question,
    is_role_membership_question,
    pronoun_reference,
    requested_attribute,
)
from relay.assistant.intent import infer_analytical_intent
from relay.assistant.schemas import (
    AssistantAnswer,
    ConversationContext,
    RoutingCatalog,
)
from relay.knowledge.terms import content_tokens
from relay.structured.query.continuity import clean_memory, parse_follow_up
from relay.structured.query.plan import DateOrder

ScopeKind = Literal[
    "independent",
    "reference",
    "continuation",
    "structured_follow_up",
    "clarification",
    "unresolved",
]
_SUBJECT_KINDS = frozenset({"person", "organisation", "topic", "document", "metric"})

_METRIC_SELECTIONS = frozenset(
    {
        "transaction-level expenditure",
        "transaction expenditure",
        "reported operating expenses",
        "operating expenses",
        "project expenditure",
        "show total project expenditure",
        "quarterly allocation",
        "annual approved budget",
        "expense date",
        "transaction date",
        "historical conversion",
        "current reference rate",
    }
)
_FOLLOW_UP_START = re.compile(
    r"^(and |also |then |now )?(what about|how about|break (that|it) down|same for|"
    r"which (quarter|month|department|one)|the (highest|lowest)|compare that|"
    r"for (q[1-4]|20\d{2})|by (quarter|month|department|currency))\b",
    re.IGNORECASE,
)
_ELLIPSIS = re.compile(r"^(?:and|also|then|now)\b", re.IGNORECASE)
_WHAT_ABOUT = re.compile(
    r"^(?:and |also |then |now )?(?:what|how) about\s+(.+)$",
    re.IGNORECASE,
)
_PERIOD_FOLLOW = re.compile(
    r"^(?:and |also |then |now )?(?:what about |how about |for )?(?:q[1-4]\b|fy\s*\d{4}\b|(?:19|20)\d{2}\b|last (?:year|quarter)\b)",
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
    subject = (incoming.subject_label or "").strip()[:200] or None
    kind = incoming.subject_kind if incoming.subject_kind in _SUBJECT_KINDS else None
    dimension = (incoming.clarification_dimension or "").strip() or None
    if dimension not in {"dataset", "metric", "attribute", "grouping", "time_period", "entity", "filter"}:
        dimension = None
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
        subject_label=subject,
        subject_kind=kind,
        clarification_dimension=dimension,
        analytical_intent=incoming.analytical_intent,
    )


@dataclass(frozen=True)
class TurnScope:
    """How the latest question uses the previous turn. Retrieval text is not evidence."""

    kind: ScopeKind
    retrieval_question: str
    latest_question: str
    scope_note: str
    use_memory: bool
    continuity: Literal["fresh", "follow_up", "clarification"]


def prepare_turn(question: str, context: ConversationContext | None, *, today: date | None = None) -> TurnScope:
    """Decide whether the latest question stands alone, continues a topic, or resolves a reference."""

    cleaned = question.strip()
    current_day = today or date.today()
    if context is None:
        return _fresh(cleaned)
    original = (context.original_question or "").strip()
    if context.pending_clarification and original and _continues_clarification(cleaned, context):
        if _unrelated_question(cleaned, original):
            return _fresh(cleaned)
        if pronoun_reference(cleaned):
            return _unresolved(cleaned, "Which person do you mean?")
        resolved = _entity_clarification(original, cleaned, context)
        if resolved is not None:
            return TurnScope(
                kind="clarification",
                retrieval_question=resolved,
                latest_question=resolved,
                scope_note=(
                    "The user named the department or person in the clarification. "
                    "Answer only that identity. Do not repeat an earlier topic or policy."
                ),
                use_memory=False,
                continuity="clarification",
            )
        if _binds_dataset(cleaned, context):
            return TurnScope(
                kind="clarification",
                retrieval_question=f"{original}\nUser clarification: {cleaned}",
                latest_question=original,
                scope_note=(
                    "The user answered only the open clarification. Keep the original metric, "
                    "aggregation, grouping, and filters, and apply the reply to that one dimension."
                ),
                use_memory=False,
                continuity="clarification",
            )
        if context.structured_memory is not None and cleaned.lower() not in _METRIC_SELECTIONS:
            intent = (context.interpreted_intent or original).strip()
            retrieval = f"{intent}\nFollow-up: {cleaned}"
        else:
            retrieval = f"{original}\nUser clarification: {cleaned}"
        return TurnScope(
            kind="clarification",
            retrieval_question=retrieval,
            latest_question=cleaned,
            scope_note="The user is answering the clarification. Use that choice with the previous metric context.",
            use_memory=context.structured_memory is not None,
            continuity="clarification",
        )
    if not original:
        return _fresh(cleaned)
    if _unrelated_question(cleaned, original):
        return _fresh(cleaned)
    if _restates_remembered_metric(cleaned, context):
        return _structured_follow_up(cleaned, original, context)
    if _analytic_follow_up(cleaned, current_day):
        parts = [original]
        if context.interpreted_intent:
            parts.append(f"Previous intent: {context.interpreted_intent}")
        if context.applied_filters:
            parts.append("Previous filters: " + "; ".join(context.applied_filters))
        parts.append(f"Follow-up: {cleaned}")
        remember = context.structured_memory is not None
        return TurnScope(
            kind="structured_follow_up" if remember else "continuation",
            retrieval_question="\n".join(parts),
            latest_question=cleaned,
            scope_note=(
                "Apply this follow-up to the previous structured query."
                if remember
                else "Answer only the latest question. Use the earlier question only to interpret it."
            ),
            use_memory=remember,
            continuity="follow_up",
        )
    if pronoun_reference(cleaned):
        label, kind = infer_subject(context)
        if _one_referent(label, kind):
            attribute = requested_attribute(cleaned)
            retrieval = f"{attribute} of {label}" if attribute and label else f"{cleaned.rstrip('?')} about {label}"
            note = (
                f"Subject: {label}. Answer only the latest question. "
                "Do not repeat the rest of the profile. Previous assistant answers are not evidence."
            )
            return TurnScope(
                kind="reference",
                retrieval_question=retrieval.strip(),
                latest_question=cleaned,
                scope_note=note,
                use_memory=False,
                continuity="follow_up",
            )
        return _unresolved(cleaned, "Which person do you mean?")
    if _ellipsis(cleaned) or _topic_continuation(cleaned, original) or _semantic_continuation(cleaned, original):
        parts = [original]
        if context.interpreted_intent:
            parts.append(f"Previous intent: {context.interpreted_intent}")
        parts.append(f"Follow-up: {cleaned}")
        return TurnScope(
            kind="continuation",
            retrieval_question="\n".join(parts),
            latest_question=cleaned,
            scope_note=(
                "Answer only the latest question. Use the earlier question to interpret the topic, "
                "and do not repeat the rest of that topic."
            ),
            use_memory=False,
            continuity="follow_up",
        )
    return _fresh(cleaned)


def expand_question(question: str, context: ConversationContext | None) -> str:
    return prepare_turn(question, context).retrieval_question


def is_follow_up(question: str, original: str) -> bool:
    current = question.strip()
    prior = original.strip()
    if not current or not prior or current.lower() == prior.lower():
        return False
    if _unrelated_question(current, prior):
        return False
    if pronoun_reference(current) or _ellipsis(current):
        return True
    if parse_follow_up(current, today=date.today()).recognized or _PERIOD_FOLLOW.search(current):
        return True
    if _analytic_marker(current):
        return True
    return _topic_continuation(current, prior) or _semantic_continuation(current, prior)


def infer_subject(context: ConversationContext) -> tuple[str | None, str | None]:
    """The previous subject, used only to resolve a later reference."""

    if context.subject_label:
        return context.subject_label, context.subject_kind or "topic"
    original = (context.original_question or "").strip()
    subject = entity_subject(original)
    if subject:
        return subject, "person"
    if original:
        return _short_topic(original), "topic"
    return None, None


def carry_subject(
    question: str,
    previous: ConversationContext | None,
    *,
    followed_up: bool,
    answer: AssistantAnswer | None = None,
) -> tuple[str | None, str | None]:
    if previous is not None and (pronoun_reference(question) or (followed_up and previous.subject_label and _topic_continuation(question, previous.original_question or ""))):
        if previous.subject_label:
            return previous.subject_label, previous.subject_kind
        return infer_subject(previous)
    evidenced = established_person(question, answer)
    if evidenced:
        return evidenced, "person"
    named = _department_head_named(answer)
    if named:
        return named, "person"
    if answer is not None and getattr(answer, "status", None) == "clarification_needed" and is_profile_question(question):
        return entity_subject(question) or _short_topic(question), "topic"
    subject = entity_subject(question)
    if subject and is_profile_question(question) and not _multiple_subjects(subject):
        return subject, "person"
    if requested_attribute(question) and previous is not None and previous.subject_label:
        return previous.subject_label, previous.subject_kind
    return _short_topic(question), "topic"


def _independent_scope(question: str) -> str:
    note = "Answer only this question. Do not include facts that belong to an earlier, unrelated question."
    if is_profile_question(question):
        note += (
            " Give a short profile from the evidence: name, title, department, reporting line, email, phone, "
            "and responsibilities. Omit anything the evidence does not contain, including a line that only "
            "says a contact detail is missing. Do not invent contact details."
        )
    return note


def _fresh(question: str) -> TurnScope:
    return TurnScope(
        kind="independent",
        retrieval_question=question,
        latest_question=question,
        scope_note=_independent_scope(question),
        use_memory=False,
        continuity="fresh",
    )


def _unresolved(question: str, clarification: str) -> TurnScope:
    return TurnScope(
        kind="unresolved",
        retrieval_question=question,
        latest_question=question,
        scope_note=clarification,
        use_memory=False,
        continuity="clarification",
    )


def _structured_follow_up(question: str, original: str, context: ConversationContext) -> TurnScope:
    parts = [original]
    if context.interpreted_intent:
        parts.append(f"Previous intent: {context.interpreted_intent}")
    if context.applied_filters:
        parts.append("Previous filters: " + "; ".join(context.applied_filters))
    parts.append(f"Follow-up: {question}")
    return TurnScope(
        kind="structured_follow_up",
        retrieval_question="\n".join(parts),
        latest_question=question,
        scope_note=(
            "Apply this follow-up to the previous structured query. "
            "A department, period, or ranking named in the latest question replaces the previous one."
        ),
        use_memory=True,
        continuity="follow_up",
    )


def _unrelated_question(question: str, prior: str) -> bool:
    """A complete question in another domain. An ellipsis still belongs to the previous turn."""

    if pronoun_reference(question) or _ellipsis(question):
        return False
    current = _families(question)
    previous = _families(prior)
    if not current or not previous:
        return False
    return current.isdisjoint(previous)


_BUSINESS_QUESTION = re.compile(
    r"\b(?:employee counts?|employees?|people|staff|headcount|"
    r"expenditure|expenditures|expenses|spent|spending|invoices?|budgets?)\b",
    re.IGNORECASE,
)
_ELLIPTICAL_FOLLOW = re.compile(
    r"^(?:and |also |then |now )?(?:break (?:that|it) down|by |per |show it|now show|"
    r"the (?:highest|lowest)|only |what about|how about|same for)\b",
    re.IGNORECASE,
)


def _restates_remembered_metric(question: str, context: ConversationContext) -> bool:
    """A full question about the same metric. Elliptical wording still uses the normal follow-up path."""

    memory = context.structured_memory
    if memory is None or memory.metric_id != "employee_count":
        return False
    if _ELLIPTICAL_FOLLOW.search(question.strip()):
        return False
    return _BUSINESS_QUESTION.search(question) is not None and bool(_families(question) & {"people"})


def prefer_established_documents(question: str, context: ConversationContext | None, routing):
    """Search documents already used for this topic instead of asking which file."""

    from relay.assistant.schemas import RoutingDecision

    if not isinstance(routing, RoutingDecision) or routing.route != "clarification" or context is None:
        return routing
    if _BUSINESS_QUESTION.search(question) and "people" in _families(question):
        return routing
    if not context.candidate_document_ids or context.last_route not in {"documents", "hybrid"}:
        return routing
    if context.last_status not in {"answered", "partial"}:
        return routing
    prior = context.original_question or ""
    current = _families(question)
    previous = _families(prior)
    if not previous or (current and current.isdisjoint(previous)):
        return routing
    if not _document_choice(routing):
        return routing
    return RoutingDecision(
        route="documents",
        interpreted_intent=routing.interpreted_intent or "Document detail",
        required_capabilities=("documents",),
        candidate_document_ids=tuple(context.candidate_document_ids),
        reasoning_summary=(
            "Documents already retrieved for this topic are searched again. "
            "The user is not asked to name a file when that choice would not change the source."
        ),
    )


def _document_choice(routing) -> bool:
    question = (routing.clarification_question or "").lower()
    options = tuple(routing.clarification_options or ())
    if options and not all(_looks_like_filename(option) for option in options):
        return False
    return "document" in question or "file" in question or bool(options)


def _looks_like_filename(value: str) -> bool:
    text = value.strip()
    return bool(re.search(r"\.[A-Za-z0-9]{1,8}$", text)) or ("_" in text and " " not in text)


def _analytic_marker(question: str) -> bool:
    if is_profile_question(question) or is_role_membership_question(question):
        return False
    return _FOLLOW_UP_START.search(question) is not None and _WHAT_ABOUT.search(question) is None


def _analytic_follow_up(question: str, today: date) -> bool:
    if is_profile_question(question) or is_role_membership_question(question):
        return False
    if parse_follow_up(question, today=today).recognized or _PERIOD_FOLLOW.search(question):
        return True
    return _analytic_marker(question)


def _ellipsis(question: str) -> bool:
    return _ELLIPSIS.search(question.strip()) is not None and not pronoun_reference(question)


_FRESH_COMMAND = re.compile(
    r"^(?:please\s+)?(?:show|list|give|display|rank|count|how many|how much)\b",
    re.IGNORECASE,
)
_TOPIC_CUES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "leave",
        re.compile(
            r"\b(?:leaves?|time\s+off|pto|vacations?|sick(?:\s+leave)?|maternity|paternity|"
            r"eligib\w*|entitlements?)\b",
            re.IGNORECASE,
        ),
    ),
    ("purchase", re.compile(r"\bpurchase\s+orders?\b|\bvendors?\b", re.IGNORECASE)),
    ("invoice", re.compile(r"\binvoices?\b|\bpayments?\b", re.IGNORECASE)),
    ("people", re.compile(r"\b(?:headcount|employees?|staff)\b", re.IGNORECASE)),
    ("spend", re.compile(r"\b(?:budgets?|expenditure|expenses?|spending)\b", re.IGNORECASE)),
    ("travel", re.compile(r"\btravel\b", re.IGNORECASE)),
    ("pay", re.compile(r"\b(?:bonus(?:es)?|pensions?|salar(?:y|ies)|payroll)\b", re.IGNORECASE)),
)


def _topic_continuation(question: str, prior: str) -> bool:
    match = _WHAT_ABOUT.search(question.strip())
    if match is None or not prior.strip():
        return False
    return bool(content_tokens(match.group(1)) & content_tokens(prior))


_NEW_QUESTION = re.compile(
    r"^(?:what|which|who|show|how|list|why|when|where|tell)\b",
    re.IGNORECASE,
)


_PERSON_NAME = re.compile(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+$")
_DEPARTMENT_CLARIFICATION = re.compile(
    r"\b(?:department\s+heads?|which\s+department|hr\s+lead|people\s*(?:&|and)\s*culture)\b",
    re.IGNORECASE,
)
_HEAD_SENTENCE = re.compile(
    r"^([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+) is the department head for ",
)


def _binds_dataset(reply: str, context: ConversationContext) -> bool:
    """A dataset or attribute choice must not reopen the previous metric."""

    if context.clarification_dimension in {"dataset", "attribute"}:
        return True
    intent = context.analytical_intent
    if intent is not None and intent.clarification_dimension in {"dataset", "attribute"}:
        return True
    if intent is not None and intent.attribute and intent.aggregation == "count_distinct":
        return True
    text = reply.strip()
    if not text or " " in text or "_" not in text:
        return False
    return any(text.lower() == option.strip().lower() for option in context.pending_options)


def _entity_clarification(original: str, reply: str, context: ConversationContext) -> str | None:
    """Turn a department or person choice into a lookup. Metric choices stay on the structured path."""

    text = reply.strip().rstrip("?").strip()
    if not text or text.lower() in _METRIC_SELECTIONS or _NEW_QUESTION.search(text):
        return None
    if _PERSON_NAME.fullmatch(text):
        return f"Who is {text}?"
    blob = f"{original}\n{context.pending_clarification or ''}"
    if _DEPARTMENT_CLARIFICATION.search(blob) and len(text.split()) <= 8:
        return f"Who is the department head for {text}?"
    return None


def _department_head_named(answer: AssistantAnswer | None) -> str | None:
    text = str(getattr(answer, "answer", "") or "").strip()
    match = _HEAD_SENTENCE.match(text)
    return match.group(1) if match else None


def _continues_clarification(question: str, context: ConversationContext) -> bool:
    """A reply to the open question. A new question is not that reply."""

    if pronoun_reference(question):
        return True
    if _matches_pending_option(question, context):
        return True
    if _NEW_QUESTION.search(question.strip()) or _FRESH_COMMAND.search(question.strip()):
        return False
    return True


def _matches_pending_option(question: str, context: ConversationContext) -> bool:
    text = question.strip().rstrip("?").lower()
    for option in context.pending_options:
        label = option.strip().lower()
        if label and (text == label or label in text or text in label):
            return True
    return False


def _families(text: str) -> set[str]:
    return {name for name, pattern in _TOPIC_CUES if pattern.search(text)}


def _semantic_continuation(question: str, prior: str) -> bool:
    """Same business topic without requiring the same words. A new command stays fresh."""

    if not question.strip() or not prior.strip() or is_profile_question(question):
        return False
    if _FRESH_COMMAND.search(question.strip()):
        return False
    current = _families(question)
    previous = _families(prior)
    if not current or not previous or current.isdisjoint(previous):
        return False
    return not (current - previous)


def _one_referent(label: str | None, kind: str | None) -> bool:
    if kind not in {"person", "organisation"} or not label or _multiple_subjects(label):
        return False
    return True


def _multiple_subjects(label: str | None) -> bool:
    if not label:
        return False
    return bool(re.search(r",|\bor\b|\band\b", label, re.IGNORECASE))


def _short_topic(question: str) -> str | None:
    text = " ".join(question.strip().split())
    if not text:
        return None
    return text[:200]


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
    # A new question owns its clarification. Only a real follow-up keeps the earlier question.
    keep_original = bool(previous and previous.original_question and followed_up)
    original = previous.original_question if keep_original else user_question.strip()
    date_order = previous.date_order if previous is not None else None
    date_order = infer_date_order(user_question, ConversationContext(date_order=date_order))
    memory = None
    if structured is not None and structured.continuity is not None and answer.status in {"answered", "partial"}:
        memory = clean_memory(structured.continuity)
    elif followed_up and previous is not None and answer.status != "answered":
        memory = previous.structured_memory
    subject_label, subject_kind = carry_subject(
        user_question,
        previous,
        followed_up=followed_up,
        answer=answer,
    )
    intent = None
    dimension = None
    if pending:
        intent = infer_analytical_intent(original or user_question, pending, options)
        dimension = intent.clarification_dimension if intent is not None else None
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
        subject_label=subject_label,
        subject_kind=subject_kind,
        clarification_dimension=dimension,
        analytical_intent=intent,
    )


def clarification_fields(answer: AssistantAnswer) -> tuple[str | None, tuple[str, ...]]:
    structured = answer.structured_evidence
    structured_question = structured.clarification_question if structured is not None else None
    structured_options = structured.clarification_options if structured is not None else ()
    if answer.routing is not None and answer.routing.clarification_question:
        options = answer.routing.clarification_options or structured_options
        return answer.routing.clarification_question, options
    if structured_question:
        return structured_question, structured_options
    if answer.status == "clarification_needed":
        return answer.answer, structured_options
    return None, ()


def accepted_document_ids(context: ConversationContext | None) -> tuple[UUID, ...]:
    if context is None:
        return ()
    return tuple(context.candidate_document_ids)


def accepted_dataset_ids(context: ConversationContext | None) -> tuple[UUID, ...]:
    if context is None:
        return ()
    return tuple(context.candidate_dataset_ids)
