"""Grounded hybrid synthesis, citation validation, and deterministic fallback."""

from __future__ import annotations

import json
import time
from typing import Any, Protocol
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.orm import Session

from relay.assistant.conflicts import classify_conflicts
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
from relay.structured.query.llm import StructuredAnswerExplainer, StructuredQueryPlanner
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
    "Rules:\n"
    "1. Answer only from document excerpts and structured results in the pack.\n"
    "2. Distinguish documented rules (policy, contract, SOP) from actual business records.\n"
    "3. Put interpretations that the evidence does not state directly into inferences.\n"
    "4. Preserve financial figures, currencies, time periods, and units exactly as supplied.\n"
    "5. Cite document excerpts only with the supplied marker numbers, like [1]. Never invent markers.\n"
    "6. Refer to structured data by dataset name and version from the pack. Do not change IDs or values.\n"
    "7. Use the provided conflict classifications. Do not invent a new classification.\n"
    "8. Explain missing evidence and warnings. Missing documents do not prove a policy does not exist.\n"
    "9. Do not claim compliance or non-compliance unless the pack contains both the rule and the records.\n"
    "10. If the pack cannot answer the question, set status to insufficient_evidence.\n"
    "11. If only one source succeeded, set status to partial and say so.\n"
    "12. If structured_results.grouped_finding is present, that sentence is the maximum or tie "
    "already computed from the SQL rows. State it, including ties and figures. Do not recalculate "
    "and do not present the other groups as if they were equal."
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
                used_fallback=True,
                synthesis_error=_provider_error_message(pack),
                routing=routing,
            ),
            session,
            workspace_id,
        )

    if pack.route != "hybrid":
        return _confirmed(_non_hybrid_answer(pack, conflicts, status, routing=routing), session, workspace_id)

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
    if session is not None and workspace_id is not None and citations:
        confirmed = confirm_answer_citations(session, workspace_id, citations)
        if len(confirmed) != len(citations):
            dropped = True
            citations = confirmed
            if not citations:
                text = ""
    if not text:
        return _confirmed(
            _finished(
                pack,
                conflicts,
                status="partial" if _has_any_evidence(pack) else "insufficient_evidence",
                answer=_fallback_text(pack, conflicts),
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
    limitations = tuple(
        dict.fromkeys(
            (
                *(item.strip() for item in draft.limitations if item and item.strip()),
                *pack.missing_notes,
            )
        )
    )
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
        if prepared and structured_status in {"answered", "clarification_needed", "unsupported", "no_data"}:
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
        "capability_failed",
    }


def _provider_error_message(pack: EvidencePack) -> str:
    for error in (pack.document_error, pack.structured_error):
        if error is not None:
            return error.message
    return "The assistant provider failed."


def _route_message(pack: EvidencePack, result: OrchestrationResult) -> str:
    if pack.route == "clarification":
        return result.routing.clarification_question or "Could you clarify your question?"
    if _sources_not_uploaded(result):
        return (
            "The required knowledge sources have not been uploaded in this workspace, "
            "so this question cannot be answered yet."
        )
    return result.routing.reasoning_summary or "The available knowledge sources cannot answer that question."


def _fallback_text(pack: EvidencePack, conflicts: tuple[EvidenceConflict, ...]) -> str:
    parts: list[str] = []
    executed = pack.required_capabilities or ()
    if executed:
        labels = []
        if "documents" in executed:
            labels.append("document retrieval")
        if "structured_data" in executed:
            labels.append("structured querying")
        parts.append("Capabilities executed: " + " and ".join(labels) + ".")
    if pack.document_error is not None:
        parts.append(f"Document retrieval failed: {pack.document_error.message}")
    if pack.structured_error is not None:
        parts.append(f"Structured querying failed: {pack.structured_error.message}")
    if pack.document_error is not None or pack.structured_error is not None:
        parts.append("This is a partial result because one knowledge source did not complete.")
    parts.extend(_document_summary(pack.documents))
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
    elif bundle.status in {"no_data", "unsupported"}:
        parts.append("No structured records were returned.")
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
    sources = pack.structured.sources if pack.structured is not None else ()
    limits = limitations or pack.missing_notes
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
        structured_evidence=pack.structured,
        conflicts=conflicts,
        inferences=inferences,
        limitations=limits,
        warnings=warnings,
        missing_evidence=pack.missing_notes,
        document_error=pack.document_error,
        structured_error=pack.structured_error,
        used_fallback=used_fallback,
        synthesis_error=synthesis_error,
        dropped_claims=dropped_claims,
    )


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
