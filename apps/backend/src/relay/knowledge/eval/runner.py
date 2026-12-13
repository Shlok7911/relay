"""Run retrieval and answer evaluation against one workspace.

The runner ingests only the files it is given. It does not call the production
assistant and it does not put expected answers into a prompt.
"""

import time
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from relay.core.config import Settings
from relay.knowledge.citations import confirm_stored_citations
from relay.knowledge.embeddings import EmbeddingProvider
from relay.knowledge.errors import KnowledgeError
from relay.knowledge.eval.cases import CORPUS_DIR, DATASET_VERSION, EvalCase, corpus_files, load_dataset
from relay.knowledge.eval.grade import grade_answer
from relay.knowledge.eval.metrics import KS, RankedHit, latency_summary, metric_at_k, summarise
from relay.knowledge.grounding import AnswerGenerator, answer_from_hits
from relay.knowledge.pipeline import ingest_document, list_documents
from relay.knowledge.retrieve import RetrievedChunk, search_chunks
from relay.knowledge.spaces import space_of
from relay.models.knowledge import ChunkEmbeddingSpace, DocumentChunk

STAGES = ("retrieval", "answer", "full")
MODES = {
    "vector": {"mode": "vector", "rerank": False},
    "hybrid": {"mode": "hybrid", "rerank": False},
    "vector_rerank": {"mode": "vector", "rerank": True},
    "hybrid_rerank": {"mode": "hybrid", "rerank": True},
}


def ingest_corpus(
    session: Session,
    workspace_id: UUID,
    embedder: EmbeddingProvider,
    settings: Settings,
    *,
    directory: Path | None = None,
    temp_root: Path,
) -> dict[str, UUID]:
    loaded: dict[str, UUID] = {}
    for path in corpus_files(directory or CORPUS_DIR):
        document = ingest_document(
            session,
            workspace_id,
            path.name,
            path.read_bytes(),
            embedder=embedder,
            settings=settings,
            temp_root=temp_root,
        )
        if document.status != "ready":
            detail = document.error_detail or document.status
            raise RuntimeError(f"{path.name} was not indexed: {detail}")
        loaded[document.filename] = document.id
    return loaded


def run_evaluation(
    session: Session,
    workspace_id: UUID,
    embedder: EmbeddingProvider,
    *,
    settings: Settings,
    dataset: Path | None = None,
    modes: Sequence[str] = ("vector", "hybrid", "vector_rerank", "hybrid_rerank"),
    ks: Sequence[int] = KS,
    generator: AnswerGenerator | None = None,
    candidate_pool: int | None = None,
    stage: str = "full",
    embedder_info: dict[str, object] | None = None,
    generator_info: dict[str, object] | None = None,
) -> dict[str, object]:
    if stage not in STAGES:
        raise ValueError("Evaluation stage must be retrieval, answer, or full.")
    unknown = [mode for mode in modes if mode not in MODES]
    if unknown:
        raise ValueError("Unknown retrieval modes: " + ", ".join(unknown))
    cases = load_dataset(dataset)
    space = space_of(embedder)
    documents = {
        filename: document_id
        for document, _count in list_documents(session, workspace_id)
        for filename, document_id in [(document.filename, document.id)]
    }
    missing = sorted({key for case in cases for key in case.expected_document_ids if key not in documents})
    if missing:
        raise RuntimeError("Evaluation documents are not in this workspace: " + ", ".join(missing))
    mixed = embedding_contract_error(
        _stored_embedding_labels(session, workspace_id),
        space.provider,
        space.model,
        dimensions=space.dimensions,
        version=space.version,
    )
    if mixed:
        raise RuntimeError(mixed)
    cutoff = max(ks)
    pool = settings.rag_candidate_pool if candidate_pool is None else candidate_pool
    generate_answers = stage in {"answer", "full"}
    embedder_meta = embedder_info or {
        "status": "unknown",
        "provider": embedder.provider,
        "model": embedder.model,
        "dimensions": embedder.dimensions,
        "version": getattr(embedder, "version", None),
    }
    generator_meta = generator_info or _generator_meta(generator, generate_answers)
    mode_reports: dict[str, object] = {}
    case_rows: list[dict[str, object]] = []
    per_mode_cases: dict[str, list[dict[str, object]]] = {mode: [] for mode in modes}
    latencies: dict[str, list[float]] = {mode: [] for mode in modes}
    answer_latencies: dict[str, list[float]] = {mode: [] for mode in modes}

    for case in cases:
        vector = embedder.embed_query(case.question)
        case_modes: dict[str, object] = {}
        for mode in modes:
            spec = MODES[mode]
            started = time.perf_counter()
            hits = search_chunks(
                session,
                workspace_id,
                vector,
                limit=cutoff,
                query_text=case.question,
                space=space,
                mode=str(spec["mode"]),
                rerank=bool(spec["rerank"]),
                candidate_pool=pool,
                rrf_k=settings.rag_rrf_k,
                vector_weight=settings.rag_hybrid_vector_weight,
                lexical_weight=settings.rag_hybrid_lexical_weight,
            )
            elapsed = (time.perf_counter() - started) * 1000
            latencies[mode].append(elapsed)
            ranked = [_ranked(hit, case) for hit in hits]
            metrics = _case_metrics(case, ranked, ks)
            answer_grade, answer_ms = _maybe_grade(
                session,
                workspace_id,
                case,
                ranked,
                hits,
                generator if generate_answers else None,
                settings,
                generate_answers=generate_answers,
            )
            if answer_ms is not None:
                answer_latencies[mode].append(answer_ms)
            case_modes[mode] = {
                "latency_ms": elapsed,
                "metrics": metrics,
                "answer": answer_grade,
                "retrieved": [_hit_row(hit, ranked_hit) for hit, ranked_hit in zip(hits, ranked, strict=True)],
            }
            per_mode_cases[mode].append({"test_id": case.test_id, "category": case.category, "metrics": metrics, "answer": answer_grade})
        case_rows.append(
            {
                "test_id": case.test_id,
                "category": case.category,
                "difficulty": case.difficulty,
                "expected_behavior": case.expected_behavior,
                "expected_answer": case.expected_answer,
                "expected_document_ids": list(case.expected_document_ids),
                "modes": case_modes,
            }
        )

    for mode in modes:
        mode_reports[mode] = _aggregate(per_mode_cases[mode], latencies[mode], answer_latencies[mode], ks)

    return {
        "dataset": DATASET_VERSION,
        "kind": _run_kind(embedder_meta, generator_meta),
        "stage": stage,
        "case_count": len(cases),
        "embedder": embedder_meta,
        "llm": generator_meta,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "configuration": {
            "chunk_size": settings.rag_chunk_size,
            "chunk_overlap": settings.rag_chunk_overlap,
            "top_k": settings.rag_top_k,
            "min_similarity": settings.rag_min_similarity,
            "default_retrieval_mode": settings.rag_retrieval_mode,
            "default_rerank": settings.rag_rerank,
            "candidate_pool": pool,
            "rrf_k": settings.rag_rrf_k,
            "hybrid_vector_weight": settings.rag_hybrid_vector_weight,
            "hybrid_lexical_weight": settings.rag_hybrid_lexical_weight,
            "evaluated_k": list(ks),
            "evaluated_modes": list(modes),
        },
        "modes": mode_reports,
        "cases": case_rows,
    }


def export_report(report: dict[str, object], path: Path) -> None:
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")


def retrieval_signature(report: dict[str, object]) -> list[dict[str, object]]:
    """Chunk order only, so two runs can be compared without timestamps."""

    signature: list[dict[str, object]] = []
    cases = report["cases"]
    if not isinstance(cases, list):
        return signature
    for case in cases:
        modes = case["modes"]
        signature.append(
            {
                "test_id": case["test_id"],
                "modes": {
                    mode: [hit["chunk_id"] for hit in payload["retrieved"]]
                    for mode, payload in modes.items()
                },
            }
        )
    return signature


def _maybe_grade(
    session: Session,
    workspace_id: UUID,
    case: EvalCase,
    ranked: list[RankedHit],
    hits: list[RetrievedChunk],
    generator: AnswerGenerator | None,
    settings: Settings,
    *,
    generate_answers: bool,
) -> tuple[dict[str, object], float | None]:
    if not generate_answers or generator is None:
        graded = grade_answer(case, ranked, None, k=settings.rag_top_k, threshold=settings.rag_min_similarity)
        return graded, None
    evidence_ready = any(
        item.covered_evidence and item.similarity >= settings.rag_min_similarity for item in ranked[: settings.rag_top_k]
    )
    if not (case.requires_insufficient_evidence or evidence_ready):
        graded = grade_answer(case, ranked, None, k=settings.rag_top_k, threshold=settings.rag_min_similarity)
        return graded, None
    started = time.perf_counter()
    try:
        answer = answer_from_hits(
            case.question,
            hits[: settings.rag_top_k],
            threshold=settings.rag_min_similarity,
            generator=generator,
        )
        answer = confirm_stored_citations(session, workspace_id, answer)
    except KnowledgeError as exc:
        elapsed = (time.perf_counter() - started) * 1000
        graded = grade_answer(
            case,
            ranked,
            None,
            k=settings.rag_top_k,
            threshold=settings.rag_min_similarity,
            answer_latency_ms=elapsed,
            error=exc.message,
        )
        return graded, elapsed
    elapsed = (time.perf_counter() - started) * 1000
    graded = grade_answer(
        case,
        ranked,
        answer,
        k=settings.rag_top_k,
        threshold=settings.rag_min_similarity,
        answer_latency_ms=elapsed,
    )
    return graded, elapsed


def _ranked(hit: RetrievedChunk, case: EvalCase) -> RankedHit:
    documents: set[str] = set()
    passages: set[str] = set()
    evidence: set[str] = set()
    if hit.filename in case.expected_document_ids:
        documents.add(hit.filename)
    for index, reference in enumerate(case.expected_source_references):
        if reference.document_id != hit.filename:
            continue
        contains = bool(reference.evidence) and reference.evidence.lower() in hit.content.lower()
        section_matches = bool(reference.section) and hit.section == reference.section
        key = f"{reference.document_id}:{index}"
        if contains or section_matches:
            passages.add(key)
        if contains:
            evidence.add(key)
    return RankedHit(
        covered_documents=frozenset(documents),
        covered_passages=frozenset(passages),
        covered_evidence=frozenset(evidence),
        similarity=hit.similarity,
    )


def _case_metrics(case: EvalCase, ranked: list[RankedHit], ks: Sequence[int]) -> dict[str, object]:
    relevant = {
        "document": len(set(case.expected_document_ids)),
        "passage": len(case.expected_source_references),
        "evidence": sum(1 for reference in case.expected_source_references if reference.evidence),
    }
    levels = {}
    for level, field, count in (
        ("document", "covered_documents", relevant["document"]),
        ("passage", "covered_passages", relevant["passage"]),
        ("evidence", "covered_evidence", relevant["evidence"]),
    ):
        levels[level] = {str(k): metric_at_k(ranked, k, field, count) for k in ks}
    return {"relevant": relevant, "levels": levels}


def _aggregate(
    rows: list[dict[str, object]],
    samples: list[float],
    answer_samples: list[float],
    ks: Sequence[int],
) -> dict[str, object]:
    levels: dict[str, dict[str, object]] = {}
    for level in ("document", "passage", "evidence"):
        levels[level] = {}
        for k in ks:
            bucket = []
            for row in rows:
                metrics = row["metrics"]
                if not isinstance(metrics, dict):
                    continue
                level_metrics = metrics["levels"][level][str(k)]
                bucket.append(level_metrics)
            levels[level][str(k)] = summarise(bucket)
    answers = [row["answer"] for row in rows if isinstance(row["answer"], dict)]
    checked = [item for item in answers if item.get("answer_checked") is True]
    return {
        "latency_ms": latency_summary(samples),
        "levels": levels,
        "answers": {
            "checked": len(checked),
            "ok": sum(1 for item in checked if item.get("answer_ok") is True),
            "correctness": _rate(checked, "correctness"),
            "groundedness": _rate(checked, "grounded"),
            "citation_correctness": _rate(checked, "citation_correct"),
            "citation_completeness": _rate(checked, "citation_complete"),
            "expected_document_precision": _mean(checked, "expected_document_precision"),
            "relevant_document_precision": _mean(checked, "relevant_document_precision"),
            "irrelevant_document_rate": _mean(checked, "irrelevant_document_rate"),
            "unsupported_claim_rate": _rate(checked, "unsupported_claim"),
            "partial_answer_correctness": _rate(
                [item for item in checked if item.get("partial_answer_ok") is not None],
                "partial_answer_ok",
            ),
            "insufficient_evidence_accuracy": _rate(
                [item for item in checked if item.get("insufficient_evidence_ok") is not None],
                "insufficient_evidence_ok",
            ),
            "conflict_detection_accuracy": _rate(
                [item for item in checked if item.get("conflict_detected") is not None],
                "conflict_detected",
            ),
            "latency_ms": latency_summary(answer_samples),
            "retrieval_failures": sum(1 for item in answers if item.get("failure_stage") == "retrieval"),
            "answer_failures": sum(1 for item in answers if item.get("failure_stage") == "answer"),
            "provider_failures": sum(1 for item in answers if item.get("failure_stage") == "provider"),
            "errors": sum(1 for item in answers if item.get("failure_stage") == "provider"),
        },
    }


def _mean(rows: list[dict[str, object]], field: str) -> float | None:
    values = [item.get(field) for item in rows if isinstance(item.get(field), (int, float))]
    if not values:
        return None
    return sum(float(item) for item in values) / len(values)


def _rate(rows: list[dict[str, object]], field: str) -> float | None:
    values = [item.get(field) for item in rows if isinstance(item.get(field), bool)]
    if not values:
        return None
    return sum(1 for item in values if item) / len(values)


def embedding_contract_error(
    stored: Sequence[tuple[object, ...]],
    provider: str,
    model: str,
    *,
    dimensions: int | None = None,
    version: str | None = None,
) -> str | None:
    """Reject a workspace whose stored spaces do not match this embedder."""

    labeled: list[tuple[str, str, int | None, str]] = []
    for row in stored:
        stored_provider = str(row[0] or "").strip() if len(row) > 0 else ""
        stored_model = str(row[1] or "").strip() if len(row) > 1 else ""
        stored_dimensions = _optional_dimension(row[2]) if len(row) > 2 else None
        stored_version = str(row[3] or "").strip() if len(row) > 3 else ""
        if not stored_provider and not stored_model and stored_dimensions is None and not stored_version:
            continue
        labeled.append((stored_provider, stored_model, stored_dimensions, stored_version))
    unexpected = []
    for stored_provider, stored_model, stored_dimensions, stored_version in labeled:
        mismatch = False
        if stored_provider and stored_provider != provider:
            mismatch = True
        if stored_model and stored_model != model:
            mismatch = True
        if dimensions is not None and stored_dimensions is not None and stored_dimensions != dimensions:
            mismatch = True
        if version and stored_version and stored_version != version:
            mismatch = True
        if mismatch:
            unexpected.append((stored_provider, stored_model, stored_dimensions, stored_version))
    if not unexpected:
        return None
    return (
        "Stored chunk embeddings do not match this evaluation embedder. "
        "Re-ingest the corpus with --ingest using the same provider. "
        "Hash and live embedding vectors are not evaluated together."
    )


def _optional_dimension(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _stored_embedding_labels(session: Session, workspace_id: UUID) -> list[tuple[object, ...]]:
    rows = session.execute(
        select(
            ChunkEmbeddingSpace.provider,
            ChunkEmbeddingSpace.model,
            ChunkEmbeddingSpace.dimensions,
            ChunkEmbeddingSpace.config_version,
        )
        .where(ChunkEmbeddingSpace.workspace_id == workspace_id)
        .distinct()
    ).all()
    if rows:
        return [(row[0], row[1], row[2], row[3]) for row in rows]
    metadata_rows = session.execute(
        select(
            DocumentChunk.chunk_metadata["embedding_provider"].astext,
            DocumentChunk.chunk_metadata["embedding_model"].astext,
            DocumentChunk.chunk_metadata["embedding_dimensions"].astext,
            DocumentChunk.chunk_metadata["embedding_version"].astext,
        )
        .where(DocumentChunk.workspace_id == workspace_id)
        .distinct()
    ).all()
    return [(row[0], row[1], row[2], row[3]) for row in metadata_rows]


def _run_kind(embedder_meta: dict[str, object], generator_meta: dict[str, object]) -> str:
    status = embedder_meta.get("status")
    live_llm = generator_meta.get("status") == "live"
    if status == "local" and live_llm:
        return "local-embeddings"
    if status == "local":
        return "local-retrieval"
    live_embedder = status == "live"
    if live_embedder and live_llm:
        return "live"
    if live_embedder:
        return "live-retrieval"
    if live_llm:
        return "live-answers-with-fallback-retrieval"
    return "deterministic"


def _generator_meta(generator: AnswerGenerator | None, generate_answers: bool) -> dict[str, object]:
    if not generate_answers:
        return {"status": "skipped", "provider": None, "model": None, "reason": "retrieval-only stage"}
    if generator is None:
        return {"status": "blocked", "provider": None, "model": None, "reason": "no answer generator was configured"}
    provider = getattr(generator, "provider", type(generator).__name__)
    model = getattr(generator, "model", None)
    return {"status": "live" if model else "configured", "provider": provider, "model": model, "reason": None}


def _hit_row(hit: RetrievedChunk, ranked: RankedHit) -> dict[str, object]:
    return {
        "chunk_id": str(hit.chunk_id),
        "document_id": str(hit.document_id),
        "document_key": hit.filename,
        "filename": hit.filename,
        "section": hit.section,
        "similarity": hit.similarity,
        "lexical_score": hit.lexical_score,
        "method": hit.method,
        "rank_before": hit.rank_before,
        "rank_after": hit.rank_after,
        "document_hit": bool(ranked.covered_documents),
        "passage_hit": bool(ranked.covered_passages),
        "evidence_hit": bool(ranked.covered_evidence),
    }
