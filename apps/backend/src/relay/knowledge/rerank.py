"""Reorder a retrieved pool with lexical overlap.

This does not call another model. It only helps when the right passage is
already in the candidate pool and cosine similarity ranked a distractor first.
It cannot recover a passage the first-stage search never returned.
"""

from collections.abc import Sequence

from dataclasses import replace

from relay.knowledge.retrieve import RetrievedChunk
from relay.knowledge.terms import content_tokens


def rerank_hits(question: str, hits: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
    question_terms = content_tokens(question)
    if not question_terms or len(hits) < 2:
        return list(hits)
    scored: list[tuple[float, float, str, RetrievedChunk]] = []
    for hit in hits:
        overlap = _overlap(question_terms, hit.content)
        blended = (0.55 * max(hit.similarity, 0.0)) + (0.45 * overlap)
        scored.append((blended, overlap, str(hit.chunk_id), hit))
    scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
    return [replace(hit, lexical_score=overlap) for _, overlap, _, hit in scored]


def _overlap(question_terms: set[str], content: str) -> float:
    if not question_terms:
        return 0.0
    return len(question_terms & content_tokens(content)) / len(question_terms)
