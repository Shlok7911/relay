"""Retrieval metrics at several cutoffs.

Document, passage, and evidence are separate. A chunk from the right document
counts as a document hit only. It counts as a passage or evidence hit when
the caller has put that reference id in the matching set.
"""

from collections.abc import Sequence
from dataclasses import dataclass

KS = (3, 5, 10)


@dataclass(frozen=True)
class RankedHit:
    covered_documents: frozenset[str]
    covered_passages: frozenset[str]
    covered_evidence: frozenset[str]
    similarity: float = 0.0


def metric_at_k(hits: Sequence[RankedHit], k: int, field: str, relevant_count: int) -> dict[str, float | None]:
    top = list(hits)[:k]
    matched = [hit for hit in top if getattr(hit, field)]
    precision = (len(matched) / len(top)) if top else 0.0
    covered: set[str] = set()
    for hit in top:
        covered.update(getattr(hit, field))
    recall = (len(covered) / relevant_count) if relevant_count else None
    return {
        "precision": precision if relevant_count else None,
        "recall": recall,
        "mrr": _reciprocal(hits, k, field) if relevant_count else None,
        "hit_rate": (1.0 if matched else 0.0) if relevant_count else None,
    }


def summarise(rows: Sequence[dict[str, float | None]]) -> dict[str, float | int | None]:
    applicable = [row for row in rows if row.get("recall") is not None]
    return {
        "cases": len(applicable),
        "recall": _mean([float(row["recall"]) for row in applicable]),
        "precision": _mean([float(row["precision"]) for row in applicable]),
        "mrr": _mean([float(row["mrr"]) for row in applicable]),
        "hit_rate": _mean([float(row["hit_rate"]) for row in applicable]),
    }


def latency_summary(samples_ms: Sequence[float]) -> dict[str, float | None]:
    if not samples_ms:
        return {"average": None, "p50": None, "p95": None}
    ordered = sorted(samples_ms)
    return {
        "average": sum(ordered) / len(ordered),
        "p50": _percentile(ordered, 0.50),
        "p95": _percentile(ordered, 0.95) if len(ordered) >= 2 else ordered[-1],
    }


def _percentile(ordered: Sequence[float], fraction: float) -> float:
    if not ordered:
        raise ValueError("Cannot compute a percentile of an empty sample.")
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def _reciprocal(hits: Sequence[RankedHit], k: int, field: str) -> float:
    for index, hit in enumerate(list(hits)[:k], start=1):
        if getattr(hit, field):
            return 1.0 / index
    return 0.0


def _mean(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)
