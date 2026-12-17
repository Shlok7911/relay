"""Grounded hybrid synthesis, citation validation, and deterministic fallback."""

from __future__ import annotations

import json
import re
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.orm import Session

from relay.assistant.conflicts import classify_conflicts, directory_count_question, headcount_statement_role
from relay.assistant.converse import answer_copies_source_structure, document_prose, suggest_questions
from relay.assistant.consistency import population_discrepancy
from relay.assistant.entities import (
    executive_contact_gap,
    executive_role,
    is_profile_question,
    role_identity_answer,
)
from relay.assistant.presentation import (
    collapse_repeated_passages,
    citation_is_present,
    detach_citation_markers,
    document_answer_is_partial,
    present_limitations,
    shape_generated_answer,
    source_is_present,
    strip_empty_sections,
    wants_detailed_answer,
)
from relay.assistant.errors import AssistantError
from relay.assistant.evidence import pack_orchestration_evidence
from relay.assistant.router import CapabilityRouter
from relay.assistant.schemas import (
    AnswerStatus,
    AssistantAnswer,
    CapabilityFailure,
    DocumentEvidenceBundle,
    EvidenceConflict,
    EvidencePack,
    ConversationContext,
    OrchestrationResult,
    RoutingCatalog,
    RoutingDecision,
    StructuredEvidenceBundle,
    SynthesisDraft,
    citation_from_item,
)
from relay.assistant.validate import confirm_answer_citations, dump_synthesis_payload, validate_synthesis
from relay.core.config import Settings, get_settings
from relay.core.llm_pace import before_model_request, retry_delay_seconds
from relay.knowledge.embeddings import EmbeddingProvider
from relay.structured.query.extremes import interpret_grouped_extreme
from relay.structured.query.llm import (
    StructuredAnswerExplainer,
    StructuredQueryPlanner,
    empty_result_explanation,
    internal_plan_wording,
)
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.plan import DateOrder

_SCHEMA_NAME = "relay_assistant_hybrid_answer"
_MAX_COMPLETION_TOKENS = 4000
_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_AUTH_STATUS = frozenset({401, 403})
_COMPLETE_FINISH = frozenset({None, "stop"})
_SUPPORTED_PROVIDERS = frozenset({"openai", "openrouter"})

_INSTRUCTIONS = (
    "You write a grounded business answer using ONLY the supplied evidence pack. "
    "You never query a database, never write SQL, and never invent sources.\n"
    "Answer first. Explain only what the question needs. Evidence stays in citation markers "
    "and in the pack, not pasted into the answer.\n"
    "The payload field answer_length is binding. When it is concise, write 2 to 4 sentences "
    "that answer the exact question, then stop. When it is detailed, a longer explanation is appropriate "
    "because the user asked for one. Do not apply a word limit that drops a figure, date, condition, "
    "exception, scope, or other qualification that would change the meaning.\n"
    "Rules:\n"
    "1. Answer only from document excerpts and structured results in the pack.\n"
    "2. Distinguish documented rules (policy, contract, SOP) from actual business records.\n"
    "3. Put interpretations that the evidence does not state directly into inferences.\n"
    "4. Preserve financial figures, currencies, time periods, and units exactly as supplied.\n"
    "5. When a sentence states a document fact, end it with the supplied marker, like [1]. "
    "Never invent markers. Do not write filenames, document titles, section names, or chunk identifiers in the answer.\n"
    "6. Refer to structured data by dataset name and version from the pack. Do not change IDs or values.\n"
    "7. Use the provided conflict classifications. Do not invent a new classification.\n"
    "8. If part of the question is not established, say what is missing in plain language. "
    "Do not say a policy does not exist just because it is absent from the pack. "
    "Do not mention retrieved excerpts, similarity, truncation, or evidence being supplied.\n"
    "9. Do not claim compliance or non-compliance unless the pack contains both the rule and the records.\n"
    "10. If the pack cannot answer the question, set status to insufficient_evidence and explain that "
    "the available documents do not establish the requested information. Do not fabricate an answer.\n"
    "11. If only one source succeeded, set status to partial and say which part could not be completed.\n"
    "12. If structured_results.grouped_finding is present, that sentence is the maximum or tie "
    "already computed from the SQL rows. State it, including ties and figures. Do not recalculate "
    "and do not present the other groups as if they were equal.\n"
    "13. Start with the direct answer. Do not repeat the question, open with a greeting, "
    "or begin with 'According to the retrieved documents'.\n"
    "14. If policy_notes say precedence is not established, say the documents appear inconsistent "
    "and should be confirmed. Never invent which policy wins.\n"
    "15. Set status to partial only when a requested fact is not established or a source failed. "
    "Leave limitations empty when the question is fully answered. A truncated excerpt is not a user warning. "
    "Limitations must name the missing fact. Never use generic retrieval notes.\n"
    "16. Do not calculate new financial totals. Repeat figures from the pack.\n"
    "17. For a concise answer, do not reproduce a retrieved passage, repeat a section heading, "
    "or summarise the whole document. State the fact in your own short sentence and end that sentence "
    "with its marker. One statement of a fact is enough. Do not open with a heading, a document title, "
    "or a restatement of the question, and do not close with a summary of what you just said.\n"
    "18. Each cited sentence must be supported by that excerpt, including every number, date, condition, "
    "exception, and geographical or time limit that changes the answer. Do not add facts, names, or numbers "
    "that the pack does not contain. If the pack does not establish the answer, set status to "
    "insufficient_evidence and say so. Do not guess.\n"
    "19. The question field is the only question to answer. answer_scope, when present, says how to use "
    "earlier context. Use it to resolve a pronoun or a topic, then answer only what was just asked. "
    "Do not repeat an earlier topic. A previous assistant answer is not in the pack and is not evidence. "
    "If several people match a who-question, ask which person and list the names from the pack.\n"
    "20. When a structured query ran and matched zero records, say that nothing was found and name the "
    "grouping or date in ordinary language. Do not quote metric identifiers, continuation instructions, "
    "join paths, or limits, and do not invent a reason for the empty result. If validation, execution, "
    "or support failed, say that the query did not succeed."
)

_WIRE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "answer", "used_document_markers", "inferences", "limitations", "notes"],
    "properties": {
        "status": {"type": "string", "enum": ["answered", "partial", "insufficient_evidence"]},
        "answer": {"type": "string"},
        "used_document_markers": {"type": "array", "items": {"type": "integer"}},
        "inferences": {"type": "array", "items": {"type": "string"}},
        "limitations": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
}


class HybridSynthesizer(Protocol):
    def synthesize(self, pack: EvidencePack, conflicts: tuple[EvidenceConflict, ...]) -> SynthesisDraft:
        """Return a structured draft from the supplied evidence only."""


class OpenAIHybridSynthesizer:
    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client
        self.provider = _provider_name(settings)
        self.model = settings.rag_llm_model.strip()

    def synthesize(self, pack: EvidencePack, conflicts: tuple[EvidenceConflict, ...]) -> SynthesisDraft:
        client = self._client if self._client is not None else _live_client(self._settings)
        payload = dump_synthesis_payload(pack, conflicts)
        messages = [
            {"role": "system", "content": _INSTRUCTIONS},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False, default=str)},
        ]
        body = _completion_request(self._settings, messages)
        raw = _complete_json(self._settings, client, body)
        try:
            return SynthesisDraft.model_validate(raw)
        except ValidationError as exc:
            raise AssistantError(
                "invalid_model_output",
                "The assistant returned an invalid hybrid answer.",
                status_code=502,
            ) from exc


def build_hybrid_synthesizer(settings: Settings, *, client: Any | None = None) -> OpenAIHybridSynthesizer:
    _require_provider_config(settings)
    return OpenAIHybridSynthesizer(settings, client=client)


def answer_workspace_question(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    router: CapabilityRouter,
    catalog: RoutingCatalog | None = None,
    embedder: EmbeddingProvider | None = None,
    retrieve_documents=None,
    query_structured=None,
    planner: StructuredQueryPlanner | None = None,
    explainer: StructuredAnswerExplainer | None = None,
    synthesizer: HybridSynthesizer | None = None,
    settings: Settings | None = None,
    date_order: DateOrder | None = None,
    memory: StructuredMemory | None = None,
    parallel: bool = True,
    conversation: ConversationContext | None = None,
) -> AssistantAnswer:
    from relay.assistant.graph.run import run_conversation

    return run_conversation(
        session,
        workspace_id,
        question,
        router=router,
        catalog=catalog,
        embedder=embedder,
        retrieve_documents=retrieve_documents,
        query_structured=query_structured,
        planner=planner,
        explainer=explainer,
        synthesizer=synthesizer,
        settings=settings,
        date_order=date_order,
        memory=memory,
        parallel=parallel,
        conversation=conversation,
    )


def compose_assistant_answer(
    result: OrchestrationResult,
    *,
    synthesizer: HybridSynthesizer | None = None,
    settings: Settings | None = None,
    session: Session | None = None,
    workspace_id: UUID | None = None,
) -> AssistantAnswer:
    pack = pack_orchestration_evidence(result)
    conflicts = classify_conflicts(pack)
    status = _initial_status(pack, result)

    routing = result.routing

    if "provider_unavailable" in routing.warnings and not _has_any_evidence(pack):
        return _confirmed(
            _finished(
                pack,
                conflicts,
                status="provider_error",
                answer=routing.reasoning_summary
                or "The language model is unavailable, so this question was not answered. Retry when it is available.",
                used_fallback=False,
                synthesis_error=_provider_error_message(pack) if pack.document_error or pack.structured_error else routing.reasoning_summary,
                routing=routing,
            ),
            session,
            workspace_id,
        )

    if pack.route in {"clarification", "unsupported"}:
        return _confirmed(
            _finished(
                pack,
                conflicts,
                status=status,
                answer=_route_message(pack, result),
                used_fallback=True,
                routing=routing,
            ),
            session,
            workspace_id,
        )

    if status == "provider_error" and not _has_any_evidence(pack):
        return _confirmed(
            _finished(
                pack,
                conflicts,
                status="provider_error",
                answer=_fallback_text(pack, conflicts),
                used_fallback=False,
                synthesis_error=_provider_error_message(pack),
                routing=routing,
            ),
            session,
            workspace_id,
        )

    if pack.route not in {"hybrid", "documents"}:
        return _confirmed(_non_hybrid_answer(pack, conflicts, status, routing=routing), session, workspace_id)

    if pack.route == "documents" and pack.document_error is not None and (
        pack.documents is None or not pack.documents.items
    ):
        return _confirmed(
            _finished(
                pack,
                conflicts,
                status="provider_error",
                answer=_retrieval_failure_message(pack.document_error),
                used_fallback=False,
                synthesis_error=pack.document_error.message,
                routing=routing,
            ),
            session,
            workspace_id,
        )

    if pack.route == "documents" and (pack.documents is None or not pack.documents.items):
        return _confirmed(
            _finished(
                pack,
                conflicts,
                status="insufficient_evidence",
                answer="The available documents do not establish that.",
                used_fallback=True,
                routing=routing,
            ),
            session,
            workspace_id,
        )

    if not _has_any_evidence(pack):
        return _confirmed(
            _finished(
                pack,
                conflicts,
                status="insufficient_evidence",
                answer=_fallback_text(pack, conflicts),
                used_fallback=True,
                routing=routing,
            ),
            session,
            workspace_id,
        )

    draft, synthesis_error = _run_synthesizer(pack, conflicts, synthesizer, settings)
    if draft is None and pack.route == "documents":
        prose = document_prose(pack, conflicts)
        return _confirmed(
            _finished(
                pack,
                conflicts,
                status="partial" if document_answer_is_partial(pack) else "answered",
                answer=prose,
                citations=tuple(citation_from_item(item) for item in pack.documents.items),
                used_fallback=True,
                synthesis_error=synthesis_error,
                limitations=(),
                routing=routing,
            ),
            session,
            workspace_id,
        )
    if draft is None:
        fallback_status = "partial" if _has_any_evidence(pack) else "provider_error"
        if synthesis_error and "unavailable" in (synthesis_error or "") and not _has_any_evidence(pack):
            fallback_status = "provider_error"
        if pack.document_error or pack.structured_error:
            fallback_status = "partial"
        return _confirmed(
            _finished(
                pack,
                conflicts,
                status=fallback_status if _has_any_evidence(pack) else "provider_error",
                answer=_fallback_text(pack, conflicts),
                citations=_retrieved_citations(pack),
                used_fallback=True,
                synthesis_error=synthesis_error,
                routing=routing,
            ),
            session,
            workspace_id,
        )

    text, citations, dropped = validate_synthesis(draft, pack)
    text = detach_citation_markers(text)
    if session is not None and workspace_id is not None and citations:
        confirmed = confirm_answer_citations(session, workspace_id, citations)
        if len(confirmed) != len(citations):
            dropped = True
            citations = confirmed
            if not citations:
                text = ""
    if not text:
        if draft.status == "insufficient_evidence":
            return _confirmed(
                _finished(
                    pack,
                    conflicts,
                    status="insufficient_evidence",
                    answer="The available documents do not establish that.",
                    citations=(),
                    used_fallback=False,
                    synthesis_error=synthesis_error,
                    dropped_claims=True,
                    inferences=tuple(item.strip() for item in draft.inferences if item.strip()),
                    limitations=tuple(item.strip() for item in draft.limitations if item.strip()),
                    routing=routing,
                ),
                session,
                workspace_id,
            )
        prose = document_prose(pack, conflicts) if pack.route == "documents" else _fallback_text(pack, conflicts)
        return _confirmed(
            _finished(
                pack,
                conflicts,
                status="partial" if _has_any_evidence(pack) else "insufficient_evidence",
                answer=prose,
                citations=_retrieved_citations(pack),
                used_fallback=True,
                synthesis_error=synthesis_error or "unsupported_claim",
                dropped_claims=True,
                inferences=tuple(item.strip() for item in draft.inferences if item.strip()),
                limitations=tuple(item.strip() for item in draft.limitations if item.strip()),
                routing=routing,
            ),
            session,
            workspace_id,
        )

    final_status = _finalize_status(pack, conflicts, draft.status, dropped)
    inferences = tuple(item.strip() for item in draft.inferences if item and item.strip())
    limitations = tuple(item.strip() for item in draft.limitations if item and item.strip())
    return _confirmed(
        _finished(
            pack,
            conflicts,
            status=final_status,
            answer=text,
            citations=citations,
            used_fallback=False,
            dropped_claims=dropped,
            inferences=inferences,
            limitations=limitations,
            synthesis_error=synthesis_error,
            routing=routing,
        ),
        session,
        workspace_id,
    )


def deterministic_fallback(pack: EvidencePack, conflicts: tuple[EvidenceConflict, ...]) -> str:
    return _fallback_text(pack, conflicts)


def _run_synthesizer(
    pack: EvidencePack,
    conflicts: tuple[EvidenceConflict, ...],
    synthesizer: HybridSynthesizer | None,
    settings: Settings | None,
) -> tuple[SynthesisDraft | None, str | None]:
    active = synthesizer
    if active is None and settings is not None:
        try:
            active = build_hybrid_synthesizer(settings)
        except AssistantError as exc:
            return None, exc.message
    if active is None:
        return None, "synthesis_not_configured"
    try:
        return active.synthesize(pack, conflicts), None
    except AssistantError as exc:
        return None, exc.message
    except Exception:
        return None, "The assistant could not synthesize an answer."


def _non_hybrid_answer(
    pack: EvidencePack,
    conflicts: tuple[EvidenceConflict, ...],
    status: AnswerStatus,
    *,
    routing: RoutingDecision | None,
) -> AssistantAnswer:
    if pack.route == "documents":
        if pack.documents is None or not pack.documents.items:
            return _finished(
                pack,
                conflicts,
                status="insufficient_evidence",
                answer=_fallback_text(pack, conflicts),
                used_fallback=True,
                routing=routing,
            )
        return _finished(
            pack,
            conflicts,
            status="answered",
            answer=_fallback_text(pack, conflicts),
            used_fallback=True,
            citations=tuple(citation_from_item(item) for item in pack.documents.items),
            routing=routing,
        )
    if pack.route == "structured_data":
        structured_status = pack.structured.status if pack.structured is not None else "unsupported"
        mapped: AnswerStatus = {
            "answered": "answered",
            "clarification_needed": "clarification_needed",
            "unsupported": "unsupported",
            "no_data": "insufficient_evidence",
        }.get(structured_status, "partial")  # type: ignore[assignment]
        prepared = pack.structured.prepared_answer if pack.structured is not None else None
        narrative = _single_currency_narrative(pack.structured) if structured_status == "answered" else None
        empty = _natural_empty_answer(pack)
        if empty:
            answer = empty
        elif narrative:
            answer = narrative
        elif prepared and structured_status in {"answered", "clarification_needed", "unsupported", "no_data"}:
            answer = prepared
        else:
            answer = _fallback_text(pack, conflicts)
        return _finished(
            pack,
            conflicts,
            status=mapped,
            answer=answer,
            used_fallback=True,
            routing=routing,
        )
    return _finished(
        pack,
        conflicts,
        status=status,
        answer=_fallback_text(pack, conflicts),
        used_fallback=True,
        routing=routing,
    )


def _initial_status(pack: EvidencePack, result: OrchestrationResult) -> AnswerStatus:
    if pack.route == "clarification":
        return "clarification_needed"
    if pack.route == "unsupported":
        if _sources_not_uploaded(result):
            return "insufficient_evidence"
        return "unsupported"
    if pack.route == "hybrid":
        doc_failed = pack.document_error is not None
        struct_failed = pack.structured_error is not None
        if doc_failed and struct_failed:
            if _is_provider_failure(pack.document_error) and _is_provider_failure(pack.structured_error):
                return "provider_error"
            return "insufficient_evidence"
        if doc_failed or struct_failed:
            return "partial"
        if not _has_any_evidence(pack):
            return "insufficient_evidence"
        return "answered"
    return "answered"


def _finalize_status(
    pack: EvidencePack,
    conflicts: tuple[EvidenceConflict, ...],
    draft_status: str,
    dropped: bool,
) -> AnswerStatus:
    if pack.document_error is not None or pack.structured_error is not None:
        return "partial"
    if document_answer_is_partial(pack):
        return "partial"
    kinds = {item.classification for item in conflicts}
    if "genuine_contradiction" in kinds:
        return "partial"
    if "missing_evidence" in kinds and _has_any_evidence(pack):
        return "partial"
    if "unresolved_ambiguity" in kinds and pack.structured is not None and pack.structured.status == "clarification_needed":
        return "clarification_needed"
    if dropped:
        return "partial"
    if draft_status == "insufficient_evidence":
        return "insufficient_evidence"
    if draft_status == "partial":
        return "partial"
    return "answered"


def _sources_not_uploaded(result: OrchestrationResult) -> bool:
    reason = (result.routing.reasoning_summary or "").lower()
    warnings = " ".join(result.routing.warnings).lower()
    text = f"{reason} {warnings}"
    return "no ready documents" in text or "no structured datasets" in text or "have not been uploaded" in text or "are available" in text


def _has_any_evidence(pack: EvidencePack) -> bool:
    if pack.documents is not None and pack.documents.items:
        return True
    return pack.structured is not None and pack.structured.has_records()


def _is_provider_failure(error: CapabilityFailure | None) -> bool:
    if error is None:
        return False
    return error.code in {
        "assistant_unavailable",
        "assistant_unauthorized",
        "assistant_insufficient_credits",
        "assistant_not_configured",
        "assistant_provider_unsupported",
        "capability_failed",
        "embedding_unavailable",
        "embedding_unauthorized",
        "embedding_insufficient_credits",
        "invalid_model_output",
    }


def _retrieval_failure_message(error: CapabilityFailure) -> str:
    if error.code.startswith("embedding_"):
        return (
            "The embedding service is unavailable, so no document passages were retrieved. "
            "The configured embedding model was not changed. Retry when embeddings are available."
        )
    return (
        "Document retrieval did not succeed, so this question was not answered from documents. "
        "No passages were retrieved. Retry when the workspace service is available."
    )


def _provider_error_message(pack: EvidencePack) -> str:
    for error in (pack.document_error, pack.structured_error):
        if error is not None:
            return error.message
    return "The assistant provider failed."


def _natural_empty_answer(pack: EvidencePack) -> str | None:
    """A successful query with no rows. Failure and unsupported results stay on their own wording."""

    bundle = pack.structured
    if bundle is None or pack.structured_error is not None or bundle.status != "answered":
        return None
    if bundle.row_count or bundle.matched_record_count:
        return None
    prepared = (bundle.prepared_answer or "").strip()
    if prepared and not internal_plan_wording(prepared):
        return prepared
    groupings = list(bundle.continuity.group_by) if bundle.continuity is not None else []
    if not groupings:
        groupings = [column.label or column.key for column in bundle.result_columns if not column.is_aggregation]
    return empty_result_explanation(
        question=pack.question,
        interpreted_intent=bundle.interpreted_intent or "",
        applied_filters=list(bundle.applied_filters),
        groupings=groupings,
    )


def _route_message(pack: EvidencePack, result: OrchestrationResult) -> str:
    if pack.route == "clarification":
        return result.routing.clarification_question or "Could you clarify your question?"
    if _sources_not_uploaded(result):
        return (
            "The required knowledge sources have not been uploaded in this workspace, "
            "so this question cannot be answered yet."
        )
    return result.routing.reasoning_summary or "The available knowledge sources cannot answer that question."


def _single_currency_narrative(bundle: StructuredEvidenceBundle | None) -> str | None:
    """One sentence for a single recorded currency total. Grouped results stay in the table."""

    if bundle is None or bundle.status != "answered":
        return None
    grouped = {column.key for column in bundle.result_columns} & {"department", "vendor", "project", "group"}
    if grouped or len(bundle.rows) != 1:
        return None
    row = bundle.rows[0]
    if any(row.get(key) for key in ("department", "vendor", "project", "group")):
        return None
    amount = _amount_text(row.get("total_amount"))
    if amount is None:
        for item in bundle.aggregations:
            if item.value is not None and item.alias != "record_count" and item.alias != "source_row_count":
                amount = _amount_text(item.value)
                if amount is not None:
                    break
    if amount is None:
        return None
    currency = _currency_text(row, bundle)
    if currency is None:
        return None
    metric = _metric_phrase(bundle.interpreted_intent)
    period = _single_period(bundle.applied_filters)
    if period:
        return f"In {period}, {metric} recorded in {currency} was {currency} {amount}."
    return f"{metric[:1].upper()}{metric[1:]} recorded in {currency} was {currency} {amount}."


def _amount_text(value: object) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError):
        return None
    return f"{number:,.2f}"


def _currency_text(row: dict, bundle: StructuredEvidenceBundle) -> str | None:
    raw = row.get("currency_code") or row.get("currency")
    if raw is not None and re.fullmatch(r"[A-Za-z]{3}", str(raw).strip()):
        return str(raw).strip().upper()
    for item in bundle.aggregations:
        if item.currency and re.fullmatch(r"[A-Za-z]{3}", item.currency):
            return item.currency.upper()
    for text in bundle.applied_filters:
        match = re.search(r"\bcurrency\s*=\s*([A-Za-z]{3})\b", text, re.IGNORECASE)
        if match:
            return match.group(1).upper()
    return None


def _single_period(filters: tuple[str, ...] | list[str]) -> str | None:
    years: list[str] = []
    for text in filters:
        for match in re.finditer(r"\b((?:19|20)\d{2})\b", text):
            if match.group(1) not in years:
                years.append(match.group(1))
    if len(years) == 1:
        return years[0]
    return None


def _metric_phrase(intent: str | None) -> str:
    text = (intent or "").strip().lower()
    for label in (
        "transaction expenditure",
        "operating expenses",
        "project expenditure",
        "invoice total",
        "department budget",
        "employee count",
    ):
        if label in text:
            return label
    if not text:
        return "the total"
    return text.split(" from ")[0].split(" for ")[0].strip() or "the total"


def _fallback_text(pack: EvidencePack, conflicts: tuple[EvidenceConflict, ...]) -> str:
    parts: list[str] = []
    narrative = _single_currency_narrative(pack.structured)
    if narrative:
        parts.append(narrative)
    if pack.document_error is not None:
        parts.append(f"Document retrieval failed: {pack.document_error.message}")
    if pack.structured_error is not None:
        parts.append(f"Structured querying failed: {pack.structured_error.message}")
    if pack.document_error is not None or pack.structured_error is not None:
        parts.append("This is a partial result because one knowledge source did not complete.")
    if not (
        directory_count_question(pack.question)
        and pack.structured is not None
        and pack.structured.has_records()
    ):
        parts.extend(_document_summary(pack.documents))
    if narrative is None:
        parts.extend(_structured_summary(pack.structured, pack.question))
    for conflict in conflicts:
        parts.append(f"{conflict.classification.replace('_', ' ')}: {conflict.summary}")
    for note in pack.missing_notes:
        parts.append(note)
    if not parts:
        return "No supporting evidence was retrieved for that question."
    return " ".join(parts)


def _retrieved_citations(pack: EvidencePack):
    """Citations for a deterministic fallback. Markers already appear in the text."""

    if pack.documents is None:
        return ()
    return tuple(citation_from_item(item) for item in pack.documents.items)


def _excerpt_preview(excerpt: str) -> str:
    """Keep the first substantive lines, not only a heading."""

    lines: list[str] = []
    for raw in excerpt.strip().splitlines():
        cleaned = raw.strip()
        if not cleaned or set(cleaned) <= set("|-: "):
            continue
        lines.append(cleaned)
        if sum(len(line) + 1 for line in lines) >= 240:
            break
    if not lines:
        return excerpt.strip().split("\n")[0][:240]
    return " ".join(lines)[:240]


def _document_summary(bundle: DocumentEvidenceBundle | None) -> list[str]:
    if bundle is None or not bundle.items:
        return []
    lines = ["Document evidence:"]
    for item in bundle.items:
        details: list[str] = []
        if item.page is not None:
            details.append(f"page {item.page}")
        if item.section:
            details.append(item.section)
        if item.version:
            details.append(f"version {item.version}")
        if item.effective_date:
            details.append(f"effective {item.effective_date}")
        where = f" ({', '.join(details)})" if details else ""
        excerpt = _excerpt_preview(item.excerpt)
        lines.append(f"[{item.marker}] {item.filename}{where}: {excerpt}")
    return lines


def _structured_summary(bundle: StructuredEvidenceBundle | None, question: str = "") -> list[str]:
    if bundle is None:
        return []
    parts: list[str] = []
    finding = bundle.prepared_answer or interpret_grouped_extreme(
        question,
        bundle.rows,
        sources=[item.provenance_label for item in bundle.sources],
    )
    if finding:
        parts.append(finding)
    if bundle.query_scope:
        parts.append(f"Query scope: {bundle.query_scope}.")
    if bundle.continuity is not None and bundle.continuity.join_summary:
        grain = bundle.continuity.source_grain or "source grain"
        parts.append(f"Approved relationship: {bundle.continuity.join_summary}. Aggregation grain: {grain}.")
    if bundle.sources:
        labels = []
        for item in bundle.sources:
            version = f" version {item.version_number}" if item.version_number is not None else ""
            ident = f"{item.dataset_name}{version}"
            if item.version_id is not None:
                ident += f" (dataset {item.dataset_id}, version id {item.version_id})"
            else:
                ident += f" (dataset {item.dataset_id})"
            labels.append(ident)
        parts.append("Structured sources: " + "; ".join(labels) + ".")
    if bundle.applied_filters:
        parts.append("Applied filters: " + "; ".join(bundle.applied_filters) + ".")
    if bundle.aggregations:
        rendered = []
        for item in bundle.aggregations:
            if item.value is None:
                continue
            value = str(item.value)
            if item.currency:
                value = f"{item.currency} {value}"
            rendered.append(f"{item.label} = {value}")
        if rendered:
            parts.append(
                f"Structured aggregations from {bundle.matched_record_count} matching record(s): "
                + "; ".join(rendered)
                + "."
            )
        elif bundle.rows and not finding:
            parts.append(
                f"Returned {bundle.row_count} grouped result row(s) from {bundle.matched_record_count} matching record(s)."
            )
    elif bundle.rows and not finding:
        parts.append(
            f"Returned {bundle.row_count} result row(s) from {bundle.matched_record_count} matching record(s)."
        )
    elif bundle.status == "clarification_needed":
        parts.append(bundle.clarification_question or "Structured querying needs clarification.")
    elif bundle.status == "no_data":
        parts.append("The structured data needed for this question is not available. No result was produced.")
    elif bundle.status == "unsupported":
        parts.append("This question is not supported by the available structured data. No result was produced.")
    if bundle.excluded_record_count:
        parts.append(f"{bundle.excluded_record_count} value(s) were excluded for data-quality reasons.")
    if bundle.warnings:
        parts.append(bundle.warnings[0])
    return parts


def _confirmed(
    answer: AssistantAnswer,
    session: Session | None,
    workspace_id: UUID | None,
) -> AssistantAnswer:
    if session is None or workspace_id is None or not answer.citations:
        return answer
    # Injected unit-test sessions are not queryable. Live sessions re-check every citation.
    if not hasattr(session, "execute"):
        return answer
    confirmed = confirm_answer_citations(session, workspace_id, answer.citations)
    if confirmed == answer.citations:
        return answer
    return answer.model_copy(update={"citations": confirmed, "dropped_claims": True})


def _finished(
    pack: EvidencePack,
    conflicts: tuple[EvidenceConflict, ...],
    *,
    status: AnswerStatus,
    answer: str,
    citations=(),
    used_fallback: bool,
    synthesis_error: str | None = None,
    dropped_claims: bool = False,
    inferences: tuple[str, ...] = (),
    limitations: tuple[str, ...] = (),
    routing: RoutingDecision | None = None,
) -> AssistantAnswer:
    warnings = tuple(
        dict.fromkeys(
            (
                *pack.routing_warnings,
                *(pack.structured.warnings if pack.structured is not None else ()),
            )
        )
    )
    answer = strip_empty_sections(collapse_repeated_passages(answer))
    if not used_fallback:
        answer = shape_generated_answer(pack.question, answer)
    excerpts = tuple(item.excerpt for item in pack.documents.items if item.kept) if pack.documents is not None else ()
    if excerpts and answer_copies_source_structure(pack.question, answer, excerpts):
        answer = document_prose(pack, conflicts)
    identity = role_identity_answer(pack.question, pack) or executive_contact_gap(pack.question, pack)
    discrepancy = None
    if identity:
        answer = identity
    else:
        discrepancy = population_discrepancy(pack)
        if discrepancy:
            answer = discrepancy
            status = "answered"
    limits = present_limitations(limitations, pack, answer)
    missing = tuple(item for item in pack.missing_notes if item in limits)
    limits = tuple(item for item in limits if item not in missing)
    if identity or discrepancy or (is_profile_question(pack.question) and "do not establish" in answer.lower()):
        missing = ()
        limits = ()
    conflicts = _visible_conflicts(pack, conflicts, answer)
    if not identity and not discrepancy:
        shortened = _concise_grouped_count(pack, answer)
        if shortened:
            answer = shortened
    citations = _usable_citations(citations, pack, answer)
    if not citations and pack.route != "structured_data" and not directory_count_question(pack.question):
        citations = _usable_citations(_citations_for_answer(answer, pack), pack, answer)
    structured = _calculation_bundle(pack)
    if structured is not None:
        present = _present_sources(structured.sources)
        if present != structured.sources:
            structured = structured.model_copy(update={"sources": present})
        sources = present
    else:
        sources = ()
    if identity and " is the " not in identity:
        citations = ()
        sources = ()
        structured = _calculation_bundle(pack, force_clear=True)
        status = "insufficient_evidence"
    elif identity:
        status = "answered"
    return AssistantAnswer(
        status=status,
        question=pack.question,
        interpreted_intent=pack.interpreted_intent,
        answer=answer,
        route=pack.route,
        routing=routing,
        citations=citations,
        structured_sources=sources,
        document_evidence=pack.documents,
        structured_evidence=structured,
        conflicts=conflicts,
        inferences=inferences,
        limitations=limits,
        warnings=warnings,
        missing_evidence=missing,
        document_error=pack.document_error,
        structured_error=pack.structured_error,
        used_fallback=used_fallback,
        synthesis_error=synthesis_error,
        dropped_claims=dropped_claims,
        suggested_questions=suggest_questions(pack, conflicts),
    )


def _concise_grouped_count(pack: EvidencePack, answer: str) -> str | None:
    """Lead with the total when the department breakdown is already in the result table."""

    if wants_detailed_answer(pack.question):
        return None
    bundle = pack.structured
    if bundle is None or bundle.status != "answered" or len(bundle.rows) < 2:
        return None
    if re.search(r"\b(how many|headcount|number of|count)\b", pack.question, re.IGNORECASE) is None:
        return None
    counts: list[int] = []
    for row in bundle.rows:
        value = _group_count(row)
        if value is None:
            return None
        counts.append(value)
    total = sum(counts)
    if re.search(r"\b(employees|people|staff|headcount)\b", pack.question, re.IGNORECASE):
        noun = "employee" if total == 1 else "employees"
    else:
        noun = "record" if total == 1 else "records"
    if re.search(r"\bdepartments?\b", pack.question, re.IGNORECASE):
        group = "department" if len(counts) == 1 else "departments"
    else:
        group = "group" if len(counts) == 1 else "groups"
    excluded = ""
    if bundle.excluded_record_count:
        excluded = f" {bundle.excluded_record_count:,} value(s) were excluded from the count."
    return f"There are {total:,} {noun} across {len(counts)} {group}.{excluded}"


def _present_sources(sources):
    return tuple(item for item in sources if source_is_present(item.dataset_name, item.dataset_id))


def _group_count(row: dict[str, Any]) -> int | None:
    for key, value in row.items():
        lowered = str(key).lower()
        if lowered not in {"record_count", "employee_count", "count"} and not lowered.endswith("_count"):
            continue
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        text = str(value).strip().replace(",", "")
        if text.isdigit():
            return int(text)
    return None


def _usable_citations(citations, pack: EvidencePack, answer: str):
    """Keep document citations that name a real passage and support the answer."""
    if pack.route == "structured_data":
        return ()
    kept = []
    for item in citations:
        if not citation_is_present(item.filename, item.excerpt):
            continue
        if (
            directory_count_question(pack.question)
            and pack.structured is not None
            and pack.structured.has_records()
            and headcount_statement_role(item.filename, item.excerpt or "") != "actual"
        ):
            continue
        replaced = False
        norm = " ".join((item.excerpt or "").lower().split())
        for index, previous in enumerate(kept):
            if previous.filename != item.filename:
                continue
            previous_norm = " ".join((previous.excerpt or "").lower().split())
            if not norm or not previous_norm:
                continue
            if norm == previous_norm or norm in previous_norm:
                replaced = True
                break
            if previous_norm in norm:
                kept[index] = item
                replaced = True
                break
        if not replaced:
            kept.append(item)
    supporting = [item for item in kept if _excerpt_supports_answer(item.excerpt or "", answer)]
    if supporting and len(supporting) < len(kept):
        return tuple(supporting)
    return tuple(kept)


def _excerpt_supports_answer(excerpt: str, answer: str) -> bool:
    """True when a retrieved passage supports at least one sentence of the answer."""

    from relay.knowledge.grounding import claim_text_supported
    from relay.knowledge.terms import content_tokens

    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", answer) if len(part.strip()) >= 12]
    if any(claim_text_supported(sentence, excerpt) for sentence in sentences):
        return True
    excerpt_tokens = content_tokens(excerpt)
    answer_tokens = content_tokens(answer)
    if not excerpt_tokens or not answer_tokens:
        return False
    overlap = excerpt_tokens & answer_tokens
    return len(overlap) >= 3 and len(overlap) / min(len(excerpt_tokens), len(answer_tokens)) >= 0.2


def _visible_conflicts(pack: EvidencePack, conflicts: tuple[EvidenceConflict, ...], answer: str) -> tuple[EvidenceConflict, ...]:
    hidden = {"missing_evidence"}
    if (
        is_profile_question(pack.question)
        or executive_role(pack.question)
        or executive_contact_gap(pack.question, pack)
        or population_discrepancy(pack)
        or "do not establish" in answer.lower()
    ):
        hidden.update({"unresolved_ambiguity", "genuine_contradiction", "apparent_discrepancy"})
    answer_l = answer.lower()
    kept = []
    for item in conflicts:
        if item.classification in hidden:
            continue
        summary = (item.summary or "").strip().lower()
        if summary and summary in answer_l:
            continue
        kept.append(item)
    return tuple(kept)


def _calculation_bundle(pack: EvidencePack, *, force_clear: bool = False) -> StructuredEvidenceBundle | None:
    bundle = pack.structured
    if bundle is None:
        return None
    meaningful = (
        not force_clear
        and not is_profile_question(pack.question)
        and (
            any(item.value is not None for item in bundle.aggregations)
            or (bundle.status == "answered" and bool(bundle.rows or bundle.applied_filters))
        )
    )
    if meaningful:
        return bundle
    return bundle.model_copy(
        update={
            "interpreted_intent": None,
            "sources": (),
            "columns_used": (),
            "column_ids": (),
            "applied_filters": (),
        }
    )


def _citations_for_answer(answer: str, pack: EvidencePack):
    """Attach a retrieved passage only when one of the answer's sentences is supported by it."""

    if pack.documents is None or executive_role(pack.question):
        return ()
    from relay.knowledge.grounding import claim_text_supported

    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", answer) if len(part.strip()) >= 40]
    if not sentences:
        return ()
    chosen = []
    for item in pack.documents.items:
        if not item.kept or not item.excerpt.strip():
            continue
        if any(claim_text_supported(sentence, item.excerpt) for sentence in sentences):
            chosen.append(citation_from_item(item))
    return tuple(chosen)


def _require_provider_config(settings: Settings) -> None:
    provider = _provider_name(settings)
    if provider not in _SUPPORTED_PROVIDERS:
        raise AssistantError(
            "assistant_provider_unsupported",
            "The configured assistant provider is not supported.",
            status_code=503,
        )
    if not _api_key(settings, provider) or not settings.rag_llm_model.strip():
        hint = (
            "Set OPENROUTER_API_KEY and RAG_LLM_MODEL before using the unified assistant."
            if provider == "openrouter"
            else "Set OPENAI_API_KEY and RAG_LLM_MODEL before using the unified assistant."
        )
        raise AssistantError("assistant_not_configured", hint, status_code=503)


def _completion_request(settings: Settings, messages: list[dict[str, str]]) -> dict[str, Any]:
    provider = _provider_name(settings)
    body: dict[str, Any] = {
        "model": settings.rag_llm_model.strip(),
        "temperature": 0,
        "max_completion_tokens": _MAX_COMPLETION_TOKENS,
        "messages": messages,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": _SCHEMA_NAME, "strict": True, "schema": _WIRE_SCHEMA},
        },
    }
    if provider == "openai":
        body["store"] = False
    if provider == "openrouter":
        body["extra_body"] = {
            "provider": {"require_parameters": True},
            "reasoning": {"effort": "low"},
        }
    return body


def _complete_json(settings: Settings, client: Any, body: dict[str, Any]) -> dict[str, Any]:
    parsed, truncated = _call_once(settings, client, body)
    if parsed is not None:
        return parsed
    if truncated:
        shorter = dict(body)
        shorter["messages"] = [
            *body["messages"],
            {"role": "user", "content": "The previous reply was cut off. Return one compact JSON object only."},
        ]
        parsed, _ = _call_once(settings, client, shorter)
        if parsed is not None:
            return parsed
    raise AssistantError(
        "invalid_model_output",
        "The assistant returned an unusable hybrid answer.",
        status_code=502,
    )


def _call_once(settings: Settings, client: Any, body: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    attempts = max(0, settings.llm_max_retries) + 1
    last_error: AssistantError | None = None
    started = time.monotonic()
    for attempt in range(1, attempts + 1):
        before_model_request(settings)
        try:
            completion = client.chat.completions.create(**body)
        except Exception as exc:
            last_error = _error_for_exception(exc)
            if attempt >= attempts or not _retryable(exc):
                raise last_error from exc
            delay = retry_delay_seconds(settings, exc, attempt, started)
            if delay is None:
                raise last_error from exc
            if delay > 0:
                time.sleep(delay)
            continue
        return _parse_completion(completion)
    if last_error is not None:
        raise last_error
    raise AssistantError("assistant_unavailable", "The assistant is unavailable.", status_code=503)


def _parse_completion(completion: Any) -> tuple[dict[str, Any] | None, bool]:
    choices = getattr(completion, "choices", None) or []
    if not choices:
        return None, False
    choice = choices[0]
    finish = getattr(choice, "finish_reason", None)
    message = getattr(choice, "message", None)
    if message is not None and getattr(message, "refusal", None):
        raise AssistantError(
            "invalid_model_output",
            "The assistant refused to synthesize that answer.",
            status_code=502,
        )
    content = getattr(message, "content", None) if message is not None else None
    parsed = None
    if isinstance(content, str) and content.strip():
        try:
            loaded = json.loads(content)
        except (json.JSONDecodeError, TypeError, ValueError):
            loaded = None
        parsed = loaded if isinstance(loaded, dict) else None
    if parsed is not None and finish in _COMPLETE_FINISH | {"length"}:
        return parsed, False
    if finish == "length":
        return None, True
    return None, False


def _live_client(settings: Settings) -> Any:
    from relay.knowledge.chat import _live_client as build_chat_client

    return build_chat_client(settings)


def _provider_name(settings: Settings) -> str:
    return settings.rag_llm_provider.strip().lower()


def _api_key(settings: Settings, provider: str) -> str | None:
    if provider == "openrouter":
        return settings.openrouter_api_key
    return settings.openai_api_key


def _retryable(exc: BaseException) -> bool:
    names = {item.__name__ for item in type(exc).mro()}
    if names & {"APITimeoutError", "APIConnectionError"}:
        return True
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and status in _RETRYABLE_STATUS


def _error_for_exception(exc: BaseException) -> AssistantError:
    names = {item.__name__ for item in type(exc).mro()}
    status = getattr(exc, "status_code", None)
    status = status if isinstance(status, int) else None
    if "APITimeoutError" in names:
        return AssistantError("assistant_unavailable", "The assistant timed out.", status_code=503)
    if status in _AUTH_STATUS:
        return AssistantError(
            "assistant_unauthorized",
            "The assistant provider rejected the API key.",
            status_code=503,
        )
    if status == 402:
        return AssistantError(
            "assistant_insufficient_credits",
            "The assistant provider has insufficient credits.",
            status_code=503,
        )
    if status == 429:
        return AssistantError(
            "assistant_unavailable",
            "The assistant provider rate-limited the request.",
            status_code=503,
        )
    if status in _RETRYABLE_STATUS or "APIConnectionError" in names:
        return AssistantError("assistant_unavailable", "The assistant is unavailable.", status_code=503)
    return AssistantError("invalid_model_output", "The assistant returned an unusable hybrid answer.", status_code=502)
