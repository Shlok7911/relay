"""Multi-part document retrieval. Similarity is not treated as complete coverage."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from uuid import UUID

from sqlalchemy.orm import Session

from relay.assistant.evidence import bundle_document_evidence
from relay.assistant.schemas import DocumentEvidenceBundle
from relay.core.config import Settings
from relay.knowledge.answer import retrieve_document_evidence
from relay.knowledge.embeddings import EmbeddingProvider
from relay.knowledge.retrieve import RetrievedChunk

_ASPECTS: tuple[tuple[str, re.Pattern[str], str, tuple[str, ...]], ...] = (
    (
        "approval",
        re.compile(r"\bwho (?:can|must|should|has to) approve\b|\bapproval authority\b", re.IGNORECASE),
        "financial approval authority threshold for this commitment",
        ("approv", "authority", "controller", "department head", "line manager"),
    ),
    (
        "procurement",
        re.compile(r"\bprocurement\b|\bwritten bids?\b|\bbid requirement\b|\bquotations?\b", re.IGNORECASE),
        "procurement policy written bid and quotation requirements",
        ("procurement", "bid", "quotation", "tender", "supplier"),
    ),
)


@dataclass(frozen=True)
class EvidenceAspect:
    key: str
    query: str
    terms: tuple[str, ...]


def question_aspects(question: str) -> tuple[EvidenceAspect, ...]:
    found: list[EvidenceAspect] = []
    for key, pattern, query, terms in _ASPECTS:
        if pattern.search(question):
            found.append(EvidenceAspect(key, query, terms))
    return tuple(found)


def coverage_gaps(question: str, excerpts: tuple[str, ...]) -> tuple[str, ...]:
    """Name each requested part that no excerpt actually discusses."""

    notes: list[str] = []
    blob = "\n".join(excerpts).lower()
    for aspect in question_aspects(question):
        if any(term in blob for term in aspect.terms):
            continue
        if aspect.key == "approval":
            notes.append(
                "The retrieved passages do not include the financial approval authority for this amount. "
                "That part is unanswered, and a similarity score on another document does not supply it."
            )
        elif aspect.key == "procurement":
            notes.append(
                "The retrieved passages do not include the procurement requirement. "
                "That part is unanswered."
            )
    return tuple(notes)


def truncated_passages(question: str, excerpts: tuple[tuple[int, str], ...]) -> tuple[int, ...]:
    """Markers whose text stops before a requirement the question asks about is visible."""

    asks_procurement = any(aspect.key == "procurement" for aspect in question_aspects(question))
    markers: list[int] = []
    for marker, text in excerpts:
        if not _cut_off(text):
            continue
        lowered = text.lower()
        if asks_procurement and any(term in lowered for term in ("procurement", "bid", "quotation")):
            if "three written" not in lowered and "written bid" not in lowered:
                markers.append(marker)
                continue
        if _cut_off(text) and len(text.strip()) >= 280:
            markers.append(marker)
    return tuple(dict.fromkeys(markers))


def truncation_note(markers: tuple[int, ...]) -> str:
    if not markers:
        return ""
    listed = ", ".join(f"[{marker}]" for marker in markers)
    return (
        f"Excerpt {listed} stops before the passage ends, and the missing requirement is not in the "
        "retrieved text. It is not stated here."
    )


def retrieve_covered_documents(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    embedder: EmbeddingProvider | None,
    settings: Settings,
    document_ids: tuple[UUID, ...] | None,
) -> DocumentEvidenceBundle:
    """Retrieve each material part of a question with the existing top-k, then merge."""

    from relay.assistant.consistency import workforce_document_query
    from relay.assistant.entities import entity_document_query

    aspects = question_aspects(question)
    queries = [question, *(aspect.query for aspect in aspects)] if len(aspects) >= 2 else [question]
    extra = entity_document_query(question)
    if extra and extra not in queries:
        queries.append(extra)
    workforce = workforce_document_query(question)
    if workforce and workforce not in queries:
        queries.append(workforce)
    merged: dict[UUID, RetrievedChunk] = {}
    hits: dict[UUID, RetrievedChunk] = {}
    total_ms = 0.0
    method = "vector"
    reranked = False
    threshold = settings.rag_min_similarity
    for query in queries:
        result = retrieve_document_evidence(
            session,
            workspace_id,
            query,
            embedder=embedder,
            settings=settings,
            document_ids=document_ids,
        )
        total_ms += result.retrieval_ms
        method = result.retrieval_method
        reranked = result.reranked
        threshold = result.threshold
        for item in result.hits:
            current = hits.get(item.chunk_id)
            if current is None or item.similarity > current.similarity:
                hits[item.chunk_id] = item
        for item in result.evidence:
            current = merged.get(item.chunk_id)
            if current is None or item.similarity > current.similarity:
                merged[item.chunk_id] = item
    if workforce and not any("planning baseline" in item.content.lower() and "employs" in item.content.lower() for item in merged.values()):
        stated = _planning_baseline_chunk(session, workspace_id, document_ids, hits)
        if stated is not None:
            merged[stated.chunk_id] = stated
    ranked = sorted(merged.values(), key=lambda item: (-item.similarity, str(item.chunk_id)))
    evidence = tuple(replace(item, marker=index) for index, item in enumerate(ranked, start=1))
    excerpts = tuple(item.content for item in evidence)
    gaps = coverage_gaps(question, excerpts)
    cut = truncated_passages(question, tuple((item.marker, item.content) for item in evidence))
    return bundle_document_evidence(
        question=question,
        hits=tuple(hits.values()),
        evidence=evidence,
        retrieval_ms=total_ms,
        retrieval_method=method,
        reranked=reranked,
        threshold=threshold,
        coverage_gaps=gaps,
        truncated_markers=cut,
    )


def _planning_baseline_chunk(session, workspace_id, document_ids, hits):
    """Keep a workforce sentence the similarity threshold did not select."""

    for item in hits.values():
        lowered = item.content.lower()
        if "planning baseline" in lowered and "employs" in lowered:
            return item
    from sqlalchemy import select

    from relay.models.knowledge import Document, DocumentChunk

    statement = (
        select(DocumentChunk, Document.filename)
        .join(
            Document,
            (Document.id == DocumentChunk.document_id)
            & (Document.workspace_id == DocumentChunk.workspace_id),
        )
        .where(
            DocumentChunk.workspace_id == workspace_id,
            DocumentChunk.content.ilike("%planning baseline%"),
            DocumentChunk.content.ilike("%employs%"),
        )
    )
    if document_ids:
        statement = statement.where(DocumentChunk.document_id.in_(document_ids))
    row = session.execute(statement.limit(1)).first()
    if row is None:
        return None
    chunk, filename = row[0], row[1]
    metadata = chunk.chunk_metadata or {}
    page = metadata.get("page")
    section = metadata.get("section")
    version = metadata.get("version")
    effective = metadata.get("effective_date")
    return RetrievedChunk(
        chunk_id=chunk.id,
        document_id=chunk.document_id,
        chunk_index=chunk.chunk_index,
        content=chunk.content,
        filename=filename,
        page=page if isinstance(page, int) else None,
        section=section if isinstance(section, str) else None,
        similarity=0.0,
        marker=0,
        lexical_score=1.0,
        version=version if isinstance(version, str) else None,
        effective_date=effective if isinstance(effective, str) else None,
        method="lexical",
    )


def _cut_off(text: str) -> bool:
    body = text.strip()
    if len(body) < 180:
        return False
    return body[-1] not in ".!?"
