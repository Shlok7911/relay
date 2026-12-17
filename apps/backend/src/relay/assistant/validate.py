"""Validate synthesis text against retrieved evidence. Model output is untrusted."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from relay.assistant.policies import relate_policies
from relay.assistant.presentation import prepare_claim, wants_detailed_answer
from relay.assistant.schemas import (
    AnswerCitation,
    DocumentEvidenceItem,
    EvidencePack,
    StructuredEvidenceBundle,
    SynthesisDraft,
    citation_from_item,
)
from relay.knowledge.grounding import claim_text_supported
from relay.knowledge.terms import identifiers, iso_dates, unit_tokens
from relay.models.enums import DocumentStatus
from relay.models.knowledge import Document, DocumentChunk
from relay.structured.query.extremes import interpret_grouped_extreme

_MARKER = re.compile(r"\[(\d+)\]")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_ISO_CURRENCY = frozenset(
    {
        "usd",
        "eur",
        "gbp",
        "qar",
        "aed",
        "sar",
        "jpy",
        "cny",
        "inr",
        "aud",
        "cad",
        "chf",
        "kwd",
        "bhd",
        "omr",
        "egp",
        "sgd",
        "hkd",
    }
)


def parse_synthesis_draft(payload: object) -> SynthesisDraft | None:
    try:
        return SynthesisDraft.model_validate(payload)
    except Exception:
        return None


def validate_synthesis(draft: SynthesisDraft, pack: EvidencePack) -> tuple[str, tuple[AnswerCitation, ...], bool]:
    """Drop unsupported claims and invented citation markers.

    Returns answer text, citations rebuilt from retrieved items, and whether any
    claim was removed.
    """

    allowed_items = _kept_items(pack)
    by_marker = {item.marker: item for item in allowed_items}
    structured_corpus = _structured_corpus(pack.structured)
    dropped = False
    parts: list[str] = []
    used: list[int] = []

    detailed = wants_detailed_answer(pack.question)
    for body, markers in _claim_spans(draft.answer):
        body = prepare_claim(body, detailed=detailed)
        if not body:
            continue
        resolved_markers = [marker for marker in markers if marker in by_marker]
        invented = bool(markers) and len(resolved_markers) != len(markers)
        if invented:
            dropped = True
        citations = [by_marker[marker] for marker in resolved_markers]
        if markers and not citations:
            dropped = True
            continue
        if not _claim_supported(body, citations, structured_corpus, pack):
            if body.strip() and (markers or _numeric_tokens(body) or identifiers(body) or iso_dates(body)):
                dropped = True
            continue
        for marker in resolved_markers:
            if marker not in used:
                used.append(marker)
        parts.append(_render(body, tuple(resolved_markers)))

    text = _join_answer(parts)
    citations = tuple(citation_from_item(by_marker[marker]) for marker in used if marker in by_marker)
    if not text:
        return "", (), True
    return text, citations, dropped


def confirm_answer_citations(
    session: Session,
    workspace_id: UUID,
    citations: Sequence[AnswerCitation],
) -> tuple[AnswerCitation, ...]:
    """Reload cited chunks. Invented or mutated identifiers are dropped."""

    if not citations:
        return ()
    stored = _load_chunks(session, workspace_id, tuple(item.chunk_id for item in citations))
    kept: list[AnswerCitation] = []
    for citation in citations:
        match = stored.get(citation.chunk_id)
        if match is None:
            continue
        chunk, document = match
        if chunk.document_id != citation.document_id or chunk.workspace_id != workspace_id:
            continue
        if document.workspace_id != workspace_id or document.status != DocumentStatus.READY.value:
            continue
        if chunk.content != citation.excerpt:
            continue
        kept.append(
            AnswerCitation(
                marker=citation.marker,
                document_id=chunk.document_id,
                chunk_id=chunk.id,
                filename=document.filename,
                page=citation.page,
                section=citation.section,
                chunk_index=chunk.chunk_index,
                excerpt=chunk.content,
                similarity=citation.similarity,
                version=citation.version,
                effective_date=citation.effective_date,
            )
        )
    return tuple(kept)


def _kept_items(pack: EvidencePack) -> tuple[DocumentEvidenceItem, ...]:
    if pack.documents is None:
        return ()
    return tuple(item for item in pack.documents.items if item.kept)


def _claim_supported(
    text: str,
    citations: Sequence[DocumentEvidenceItem],
    structured_corpus: str,
    pack: EvidencePack,
) -> bool:
    plain = _MARKER.sub("", text).strip()
    if not plain:
        return False
    if _uncited_document_span(plain, citations, pack):
        corpus = "\n".join(item.excerpt for item in pack.documents.items if item.kept) if pack.documents is not None else ""
        return bool(corpus) and claim_text_supported(plain, corpus)
    excerpt = "\n".join(item.excerpt for item in citations)
    combined = "\n".join(part for part in (excerpt, structured_corpus) if part)
    if not combined.strip():
        return False
    # The asked amount is the user's figure. It does not have to be reprinted in the table.
    allowed_numbers = set(_numeric_tokens(combined)) | set(_numeric_tokens(pack.question))
    if any(token not in allowed_numbers for token in _numeric_tokens(plain)):
        return False
    if any(unit not in unit_tokens(combined) and unit not in _ISO_CURRENCY for unit in unit_tokens(plain)):
        if any(token not in combined.lower() for token in _currencies(plain)):
            return False
    if any(item not in identifiers(combined) for item in identifiers(plain)):
        return False
    if any(item not in iso_dates(combined) for item in iso_dates(plain)):
        return False
    if citations:
        leftover = set(_numeric_tokens(plain)) - set(_numeric_tokens(excerpt)) - set(_numeric_tokens(pack.question))
        structured_numbers = set(_numeric_tokens(structured_corpus))
        if leftover and leftover <= structured_numbers:
            if pack.structured is not None and _refers_to_structured(plain, pack.structured):
                return True
            return claim_text_supported(_without_numbers(plain), excerpt)
        return claim_text_supported(plain, excerpt)
    if pack.structured is None or not pack.structured.has_records():
        return not _numeric_tokens(plain)
    return _refers_to_structured(plain, pack.structured) or not _numeric_tokens(plain)


def _without_numbers(text: str) -> str:
    return _NUMBER.sub("", text)


def _refers_to_structured(text: str, bundle: StructuredEvidenceBundle) -> bool:
    lowered = text.lower()
    for source in bundle.sources:
        if source.dataset_name.lower() in lowered:
            return True
        if source.table_name and source.table_name.lower() in lowered:
            return True
        if source.version_number is not None and f"v{source.version_number}" in lowered:
            return True
        if str(source.dataset_id) in text or (source.version_id and str(source.version_id) in text):
            return True
    return "dataset" in lowered or "record" in lowered or "version" in lowered


def _structured_corpus(bundle: StructuredEvidenceBundle | None) -> str:
    if bundle is None:
        return ""
    payload: dict[str, Any] = {
        "sources": [
            {
                "dataset_id": str(item.dataset_id),
                "dataset_name": item.dataset_name,
                "version_id": str(item.version_id) if item.version_id else None,
                "version_number": item.version_number,
                "table_id": str(item.table_id) if item.table_id else None,
                "table_name": item.table_name,
            }
            for item in bundle.sources
        ],
        "column_ids": [str(item) for item in bundle.column_ids],
        "applied_filters": list(bundle.applied_filters),
        "aggregations": [
            {
                "label": item.label,
                "value": item.value,
                "currency": item.currency,
                "excluded_count": item.excluded_count,
                "table_id": str(item.table_id),
                "column_id": str(item.column_id) if item.column_id else None,
            }
            for item in bundle.aggregations
        ],
        "rows": list(bundle.rows),
        "matched_record_count": bundle.matched_record_count,
        "excluded_record_count": bundle.excluded_record_count,
        "warnings": list(bundle.warnings),
    }
    return json.dumps(payload, ensure_ascii=False, default=str)


def dump_synthesis_payload(pack: EvidencePack, conflicts: Sequence[Any]) -> dict[str, Any]:
    """Evidence sent to the synthesis model. No SQL and no extra database access."""

    documents = []
    if pack.documents is not None:
        for item in pack.documents.items:
            documents.append(
                {
                    "marker": item.marker,
                    "filename": item.filename,
                    "page": item.page,
                    "section": item.section,
                    "chunk_index": item.chunk_index,
                    "excerpt": item.excerpt,
                    "similarity": item.similarity,
                    "version": item.version,
                    "effective_date": item.effective_date,
                }
            )
    structured = None
    if pack.structured is not None:
        structured = {
            "status": pack.structured.status,
            "interpreted_intent": pack.structured.interpreted_intent,
            "sources": [
                {
                    "dataset_id": str(item.dataset_id),
                    "dataset_name": item.dataset_name,
                    "version_id": str(item.version_id) if item.version_id else None,
                    "version_number": item.version_number,
                    "table_id": str(item.table_id) if item.table_id else None,
                    "table_name": item.table_name,
                    "filename": item.filename,
                }
                for item in pack.structured.sources
            ],
            "column_ids": [str(item) for item in pack.structured.column_ids],
            "applied_filters": list(pack.structured.applied_filters),
            "aggregations": [
                {
                    "label": item.label,
                    "function": item.function,
                    "value": item.value,
                    "currency": item.currency,
                    "table_id": str(item.table_id),
                    "column_id": str(item.column_id) if item.column_id else None,
                    "excluded_count": item.excluded_count,
                }
                for item in pack.structured.aggregations
            ],
            "rows": list(pack.structured.rows[:50]),
            "grouped_finding": pack.structured.prepared_answer
            or interpret_grouped_extreme(
                pack.question,
                pack.structured.rows,
                sources=[item.provenance_label for item in pack.structured.sources],
            ),
            "row_count": pack.structured.row_count,
            "matched_record_count": pack.structured.matched_record_count,
            "excluded_record_count": pack.structured.excluded_record_count,
            "warnings": list(pack.structured.warnings),
            "exclusions": pack.structured.exclusions.model_dump(mode="json"),
        }
    return {
        "question": pack.question,
        "answer_length": "detailed" if wants_detailed_answer(pack.question) else "concise",
        "interpreted_intent": pack.interpreted_intent,
        "document_evidence": documents,
        "structured_results": structured,
        "conflicts": [
            {
                "classification": item.classification,
                "summary": item.summary,
                "document_markers": list(item.document_markers),
                "structured_labels": list(item.structured_labels),
            }
            for item in conflicts
        ],
        "warnings": list(pack.routing_warnings),
        "answer_scope": pack.scope_note,
        "missing_evidence": list(pack.missing_notes),
        "coverage_gaps": list(pack.documents.coverage_gaps) if pack.documents is not None else [],
        "truncated_excerpts": list(pack.documents.truncated_markers) if pack.documents is not None else [],
        "policy_notes": relate_policies(
            tuple((item.filename, item.excerpt) for item in pack.documents.items) if pack.documents is not None else (),
            tuple(
                f"{item.currency + ' ' if item.currency else ''}{item.value}".strip()
                for item in (pack.structured.aggregations if pack.structured is not None else ())
                if item.value is not None
            ),
        ).text,
        "document_error": None
        if pack.document_error is None
        else {"code": pack.document_error.code, "message": pack.document_error.message},
        "structured_error": None
        if pack.structured_error is None
        else {"code": pack.structured_error.code, "message": pack.structured_error.message},
    }


def _numeric_tokens(text: str) -> list[str]:
    found: list[str] = []
    for match in _NUMBER.finditer(text.replace(",", "")):
        token = match.group(0)
        if token.endswith("."):
            token = token[:-1]
        if token:
            found.append(token)
    return found


def _currencies(text: str) -> set[str]:
    return {match.group(1).lower() for match in re.finditer(r"\b([A-Za-z]{3})\b", text) if match.group(1).lower() in _ISO_CURRENCY}


def _claim_spans(answer: str) -> list[tuple[str, tuple[int, ...]]]:
    spans: list[tuple[str, tuple[int, ...]]] = []
    text_parts: list[str] = []
    markers: list[int] = []

    def flush() -> None:
        body = "".join(text_parts).strip()
        if body or markers:
            spans.append((body, tuple(dict.fromkeys(markers))))
        text_parts.clear()
        markers.clear()

    for token in re.split(r"(\[\d+\])", answer):
        match = _MARKER.fullmatch(token)
        if match:
            markers.append(int(match.group(1)))
            continue
        if markers and token.strip() and re.search(r"[.!?]\s*$", "".join(text_parts)):
            flush()
        if markers and re.search(r"[.!?]\s+\S", token):
            head, tail = re.split(r"(?<=[.!?])\s+", token, maxsplit=1)
            text_parts.append(head)
            flush()
            text_parts.append(tail)
            continue
        text_parts.append(token)
    flush()
    merged: list[tuple[str, tuple[int, ...]]] = []
    for body, marks in spans:
        if not body and marks and merged:
            previous, previous_marks = merged[-1]
            merged[-1] = (previous, tuple(dict.fromkeys((*previous_marks, *marks))))
            continue
        if body or marks:
            merged.append((body, marks))
    return merged


def _uncited_document_span(plain: str, citations: Sequence[DocumentEvidenceItem], pack: EvidencePack) -> bool:
    """A short heading may stand without a marker when the excerpts already use those words."""

    if citations or pack.documents is None or not any(item.kept and item.excerpt.strip() for item in pack.documents.items):
        return False
    if pack.structured is not None and pack.structured.has_records():
        return False
    if _numeric_tokens(plain) or identifiers(plain) or iso_dates(plain):
        return False
    if len(plain) > 80:
        return False
    return True


def _join_answer(parts: list[str]) -> str:
    pieces = [part.strip() for part in parts if part and part.strip()]
    if not pieces:
        return ""
    rendered = [pieces[0]]
    for piece in pieces[1:]:
        previous = rendered[-1]
        if _block_boundary(previous, piece):
            rendered.append("\n" + piece)
        else:
            rendered.append(" " + piece)
    return "".join(rendered).strip()


def _block_boundary(previous: str, piece: str) -> bool:
    if "\n" in previous or "\n" in piece or previous.endswith(":"):
        return True
    heading = r"(?:#{1,3}\s+\S.*|\*\*[^*]+\*\*|[-*]\s+\S.*|\d+\.\s+\S.*)"
    if re.fullmatch(heading, piece) or re.fullmatch(heading, previous.split("\n")[-1]):
        return True
    return False


def _render(body: str, markers: tuple[int, ...]) -> str:
    if not markers:
        return body.strip()
    suffix = " ".join(f"[{marker}]" for marker in markers)
    return f"{body.rstrip()} {suffix}".strip()


def _load_chunks(session: Session, workspace_id: UUID, chunk_ids: tuple[UUID, ...]):
    rows = session.execute(
        select(DocumentChunk, Document)
        .join(
            Document,
            (Document.id == DocumentChunk.document_id) & (Document.workspace_id == DocumentChunk.workspace_id),
        )
        .where(
            DocumentChunk.workspace_id == workspace_id,
            Document.workspace_id == workspace_id,
            DocumentChunk.id.in_(chunk_ids),
            Document.status == DocumentStatus.READY.value,
        )
    ).all()
    return {chunk.id: (chunk, document) for chunk, document in rows}
