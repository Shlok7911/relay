"""Cosine search over chunks that belong to one workspace.

Optional keyword search and lexical reranking never replace the workspace
predicate. A metadata filter is an extra AND, not an alternate scope.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from relay.core.logging import get_logger
from relay.knowledge.errors import KnowledgeConfigError
from relay.knowledge.fields import document_version, effective_date, page_number, section_name
from relay.knowledge.spaces import EmbeddingSpace, vector_column
from relay.knowledge.terms import keyword_query
from relay.models.enums import DocumentStatus
from relay.models.knowledge import EMBEDDING_DIMENSIONS, ChunkEmbeddingSpace, Document, DocumentChunk

logger = get_logger(__name__)

_RRF_K = 60


@dataclass(frozen=True)
class RetrievalFilter:
    """Optional narrowing. Empty fields leave that dimension unconstrained.

    Status defaults to ready documents. Passing statuses replaces that default
    and still keeps the workspace predicate.
    """

    document_ids: tuple[UUID, ...] = ()
    content_types: tuple[str, ...] = ()
    statuses: tuple[str, ...] = ()
    page: int | None = None
    section: str | None = None


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    chunk_index: int
    content: str
    filename: str
    page: int | None
    section: str | None
    similarity: float
    marker: int
    lexical_score: float = 0.0
    version: str | None = None
    effective_date: str | None = None
    rank_before: int = 0
    rank_after: int = 0
    method: str = "vector"


def search_chunks(
    session: Session,
    workspace_id: UUID,
    vector: Sequence[float],
    *,
    limit: int,
    query_text: str | None = None,
    mode: str = "vector",
    rerank: bool = False,
    candidate_pool: int = 20,
    filters: RetrievalFilter | None = None,
    rrf_k: int = _RRF_K,
    vector_weight: float = 1.0,
    lexical_weight: float = 1.0,
    space: EmbeddingSpace | None = None,
) -> list[RetrievedChunk]:
    if limit < 1:
        raise ValueError("Retrieval limit must be at least 1.")
    if mode not in {"vector", "hybrid"}:
        raise ValueError("Retrieval mode must be vector or hybrid.")
    _require_query_width(vector, space)
    pool = max(limit, candidate_pool) if mode == "hybrid" or rerank else limit
    vector_hits = _vector_hits(session, workspace_id, vector, limit=pool, filters=filters, space=space)
    ranked = vector_hits
    if mode == "hybrid" and query_text and query_text.strip():
        lexical_hits = _lexical_hits(session, workspace_id, query_text, limit=pool, filters=filters, space=space)
        lexical_hits = _with_cosine(session, workspace_id, vector, lexical_hits, vector_hits, filters, space)
        ranked = _fuse(vector_hits, lexical_hits, rrf_k=rrf_k, vector_weight=vector_weight, lexical_weight=lexical_weight)
    ranked = _with_ranks(ranked, method=mode)
    if rerank and query_text and query_text.strip():
        from relay.knowledge.rerank import rerank_hits

        before = {hit.chunk_id: hit.rank_before for hit in ranked}
        ranked = [
            replace(hit, rank_before=before.get(hit.chunk_id, index), rank_after=index, method=mode)
            for index, hit in enumerate(rerank_hits(query_text, ranked), start=1)
        ]
    return ranked[:limit]


def retrieval_statement(
    workspace_id: UUID,
    vector: Sequence[float],
    *,
    limit: int,
    filters: RetrievalFilter | None = None,
    chunk_ids: Sequence[UUID] | None = None,
    space: EmbeddingSpace | None = None,
):
    dimensions = space.dimensions if space is not None else EMBEDDING_DIMENSIONS
    column = vector_column(dimensions)
    distance = column.cosine_distance(_query_vector(vector, dimensions))
    clauses = _scope(workspace_id, filters, space)
    clauses.append(column.is_not(None))
    if chunk_ids:
        clauses.append(DocumentChunk.id.in_(tuple(chunk_ids)))
    return (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            DocumentChunk.chunk_index,
            DocumentChunk.content,
            DocumentChunk.chunk_metadata,
            Document.filename,
            distance.label("distance"),
        )
        .join(
            Document,
            (Document.id == DocumentChunk.document_id)
            & (Document.workspace_id == DocumentChunk.workspace_id),
        )
        .where(*clauses)
        .order_by(distance, DocumentChunk.id)
        .limit(limit)
    )


def lexical_statement(
    workspace_id: UUID,
    tsquery: str,
    *,
    limit: int,
    filters: RetrievalFilter | None = None,
    space: EmbeddingSpace | None = None,
):
    document_terms = func.to_tsvector("simple", DocumentChunk.content)
    query = func.to_tsquery("simple", tsquery)
    rank = func.ts_rank_cd(document_terms, query)
    return (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            DocumentChunk.chunk_index,
            DocumentChunk.content,
            DocumentChunk.chunk_metadata,
            Document.filename,
            rank.label("rank"),
        )
        .join(
            Document,
            (Document.id == DocumentChunk.document_id)
            & (Document.workspace_id == DocumentChunk.workspace_id),
        )
        .where(*_scope(workspace_id, filters, space), document_terms.bool_op("@@")(query))
        .order_by(rank.desc(), DocumentChunk.id)
        .limit(limit)
    )


def _vector_hits(
    session: Session,
    workspace_id: UUID,
    vector: Sequence[float],
    *,
    limit: int,
    filters: RetrievalFilter | None,
    chunk_ids: Sequence[UUID] | None = None,
    space: EmbeddingSpace | None = None,
) -> list[RetrievedChunk]:
    if chunk_ids is not None and not chunk_ids:
        return []
    statement = retrieval_statement(
        workspace_id,
        vector,
        limit=limit,
        filters=filters,
        chunk_ids=chunk_ids,
        space=space,
    )
    return [_from_vector_row(row) for row in session.execute(statement).all()]


def _lexical_hits(
    session: Session,
    workspace_id: UUID,
    query_text: str,
    *,
    limit: int,
    filters: RetrievalFilter | None,
    space: EmbeddingSpace | None = None,
) -> list[RetrievedChunk]:
    tsquery = keyword_query(query_text)
    if tsquery is None:
        return []
    statement = lexical_statement(workspace_id, tsquery, limit=limit, filters=filters, space=space)
    try:
        with session.begin_nested():
            rows = session.execute(statement).all()
    except Exception:
        logger.warning("keyword retrieval failed error=%s", "tsquery")
        return []
    hits: list[RetrievedChunk] = []
    for row in rows:
        hit = _from_metadata_row(row, similarity=0.0, lexical_score=float(row.rank))
        hits.append(hit)
    return hits


def _with_cosine(
    session: Session,
    workspace_id: UUID,
    vector: Sequence[float],
    lexical_hits: list[RetrievedChunk],
    vector_hits: list[RetrievedChunk],
    filters: RetrievalFilter | None,
    space: EmbeddingSpace | None,
) -> list[RetrievedChunk]:
    known = {hit.chunk_id: hit for hit in vector_hits}
    missing = [hit.chunk_id for hit in lexical_hits if hit.chunk_id not in known]
    extras = {
        hit.chunk_id: hit
        for hit in _vector_hits(
            session,
            workspace_id,
            vector,
            limit=max(len(missing), 1),
            filters=filters,
            chunk_ids=missing,
            space=space,
        )
    }
    merged: list[RetrievedChunk] = []
    for hit in lexical_hits:
        cosine = known.get(hit.chunk_id) or extras.get(hit.chunk_id)
        if cosine is None:
            continue
        merged.append(replace(cosine, lexical_score=hit.lexical_score))
    return merged


def _fuse(
    vector_hits: Sequence[RetrievedChunk],
    lexical_hits: Sequence[RetrievedChunk],
    *,
    rrf_k: int = _RRF_K,
    vector_weight: float = 1.0,
    lexical_weight: float = 1.0,
) -> list[RetrievedChunk]:
    scores: dict[UUID, float] = {}
    by_id: dict[UUID, RetrievedChunk] = {}
    lexical_scores: dict[UUID, float] = {}
    k = max(int(rrf_k), 1)
    for rank, hit in enumerate(vector_hits, start=1):
        by_id[hit.chunk_id] = hit
        scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + (vector_weight / (k + rank))
    for rank, hit in enumerate(lexical_hits, start=1):
        by_id.setdefault(hit.chunk_id, hit)
        lexical_scores[hit.chunk_id] = hit.lexical_score
        scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + (lexical_weight / (k + rank))
    ordered = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], str(chunk_id)))
    fused: list[RetrievedChunk] = []
    for chunk_id in ordered:
        hit = by_id[chunk_id]
        fused.append(replace(hit, lexical_score=lexical_scores.get(chunk_id, hit.lexical_score)))
    return fused


def _with_ranks(hits: Sequence[RetrievedChunk], *, method: str) -> list[RetrievedChunk]:
    return [
        replace(hit, rank_before=index, rank_after=index, method=method)
        for index, hit in enumerate(hits, start=1)
    ]


def _scope(workspace_id: UUID, filters: RetrievalFilter | None, space: EmbeddingSpace | None = None) -> list:
    active = filters if filters is not None else RetrievalFilter()
    clauses: list = [DocumentChunk.workspace_id == workspace_id]
    if space is not None:
        clauses.append(
            DocumentChunk.id.in_(
                select(ChunkEmbeddingSpace.chunk_id).where(
                    ChunkEmbeddingSpace.workspace_id == workspace_id,
                    ChunkEmbeddingSpace.provider == space.provider,
                    ChunkEmbeddingSpace.model == space.model,
                    ChunkEmbeddingSpace.dimensions == space.dimensions,
                    ChunkEmbeddingSpace.config_version == space.version,
                )
            )
        )
    if active.statuses:
        clauses.append(Document.status.in_(tuple(active.statuses)))
    else:
        clauses.append(Document.status == DocumentStatus.READY.value)
    if active.document_ids:
        clauses.append(DocumentChunk.document_id.in_(tuple(active.document_ids)))
    if active.content_types:
        clauses.append(Document.content_type.in_(tuple(active.content_types)))
    if active.page is not None:
        clauses.append(DocumentChunk.chunk_metadata["page"].astext == str(active.page))
    if active.section:
        clauses.append(DocumentChunk.chunk_metadata["section"].astext == active.section)
    return clauses


def _from_vector_row(row) -> RetrievedChunk:
    distance = float(row.distance)
    return _from_metadata_row(row, similarity=1.0 - distance, lexical_score=0.0)


def _from_metadata_row(row, *, similarity: float, lexical_score: float) -> RetrievedChunk:
    metadata = row.chunk_metadata if isinstance(row.chunk_metadata, dict) else {}
    return RetrievedChunk(
        chunk_id=row.id,
        document_id=row.document_id,
        chunk_index=row.chunk_index,
        content=row.content,
        filename=row.filename,
        page=page_number(metadata),
        section=section_name(metadata),
        similarity=similarity,
        marker=0,
        lexical_score=lexical_score,
        version=document_version(metadata),
        effective_date=effective_date(metadata),
    )


def _require_query_width(vector: Sequence[float], space: EmbeddingSpace | None) -> None:
    expected = space.dimensions if space is not None else EMBEDDING_DIMENSIONS
    if len(vector) != expected:
        raise KnowledgeConfigError(
            "embedding_dimension_mismatch",
            f"The query vector has {len(vector)} dimensions, but this embedding space stores {expected}.",
        )


def _query_vector(vector: Sequence[float], dimensions: int):
    from sqlalchemy import cast, literal

    text = "[" + ",".join(str(float(item)) for item in vector) + "]"
    return cast(literal(text), Vector(dimensions))
