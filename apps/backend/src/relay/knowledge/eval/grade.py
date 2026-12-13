"""Separate a missed retrieval from a weak answer.

Answer grading looks at cited excerpts, not at whether the model repeated the
answer key in its own words. The answer key is never sent to the assistant.
"""

import re
from collections.abc import Sequence

from relay.knowledge.eval.cases import EvalCase
from relay.knowledge.eval.metrics import RankedHit
from relay.knowledge.grounding import GroundedAnswer, cited_facts_cover, claim_text_supported

_MARKER = re.compile(r"\[\d+\]")


def grade_answer(
    case: EvalCase,
    hits: Sequence[RankedHit],
    answer: GroundedAnswer | None,
    *,
    k: int,
    threshold: float,
    answer_latency_ms: float | None = None,
    error: str | None = None,
) -> dict[str, object]:
    detail = _answer_detail(answer, answer_latency_ms, error)
    if error:
        return _result(False, False, "provider", "provider_error", detail)
    if case.requires_insufficient_evidence:
        if answer is None:
            return _result(False, None, None, "not_run", detail)
        ok = answer.insufficient_evidence and not answer.citations
        quality = _citation_quality(case, answer)
        detail.update(
            {
                "correctness": ok,
                "grounded": ok,
                "citation_correct": ok,
                "citation_complete": ok,
                "unsupported_claim": not ok,
                "insufficient_evidence_ok": ok,
                **quality,
            }
        )
        return _result(True, ok, None if ok else "answer", "insufficient_evidence" if ok else "invented_answer", detail)

    in_top = any(hit.covered_evidence for hit in list(hits)[:k])
    above = any(hit.covered_evidence and hit.similarity >= threshold for hit in list(hits)[:k])
    if not in_top:
        return _result(answer is not None, False, "retrieval", "not_in_top_k", detail)
    if not above:
        return _result(answer is not None, False, "retrieval", "below_similarity_threshold", detail)
    if answer is None:
        return _result(False, None, None, "not_run", detail)
    return _grade_generated(case, answer, detail)


def _grade_generated(case: EvalCase, answer: GroundedAnswer, detail: dict[str, object]) -> dict[str, object]:
    cited = "\n".join(item.excerpt for item in answer.citations)
    expected = [reference.evidence for reference in case.expected_source_references if reference.evidence]
    found = [item for item in expected if item.lower() in cited.lower()]
    forbidden = any(item.lower() in answer.answer.lower() for item in case.forbidden_claims)
    grounded = cited_facts_cover(answer.answer, cited) if cited else False
    if not grounded:
        forbidden = True
    quality = _citation_quality(case, answer)
    citation_correct = quality["citation_relevant"]
    citation_complete = len(found) == len(expected) if expected else not answer.citations
    unsupported = (not grounded) or any(item.lower() in answer.answer.lower() for item in case.forbidden_claims)
    conflict_ok: bool | None = None
    if case.expected_behavior == "conflict":
        conflict_ok = len(answer.conflicts) >= 1 and not answer.insufficient_evidence
        ok = citation_complete and conflict_ok and not forbidden
        reason = "grounded" if ok else "conflict_not_reported" if not conflict_ok else "answer_not_supported"
    elif case.expected_behavior == "partial":
        ok = citation_complete and not answer.insufficient_evidence and not forbidden and bool(answer.inferences)
        reason = "grounded" if ok else "answer_not_supported"
    elif case.expected_behavior == "ambiguous":
        needed = min(2, len(expected))
        ok = len(found) >= needed and not answer.insufficient_evidence and not forbidden
        reason = "grounded" if ok else "answer_not_supported"
    else:
        ok = citation_complete and not answer.insufficient_evidence and not forbidden
        reason = "grounded" if ok else "answer_not_supported"
    detail.update(
        {
            "correctness": ok,
            "grounded": grounded and not forbidden,
            "citation_correct": citation_correct,
            "citation_complete": citation_complete,
            "unsupported_claim": unsupported,
            "conflict_detected": conflict_ok,
            "partial_answer_ok": ok if case.expected_behavior == "partial" else None,
            **quality,
        }
    )
    return _result(True, ok, None if ok else "answer", reason, detail)


def _citation_quality(case: EvalCase, answer: GroundedAnswer) -> dict[str, object]:
    """Separate expected, supporting, and irrelevant cited documents."""

    grouped: dict[str, list[str]] = {}
    for item in answer.citations:
        grouped.setdefault(item.filename, []).append(item.excerpt)
    if not grouped:
        return {
            "citation_relevant": True,
            "expected_document_precision": None,
            "relevant_document_precision": None,
            "irrelevant_document_rate": None,
            "irrelevant_documents": [],
            "relevant_extra_documents": [],
        }
    expected = set(case.expected_document_ids)
    irrelevant: list[str] = []
    relevant_extra: list[str] = []
    for filename, excerpts in grouped.items():
        blob = "\n".join(excerpts)
        expected_hit = filename in expected or any(
            reference.document_id == filename
            and reference.evidence
            and reference.evidence.lower() in blob.lower()
            for reference in case.expected_source_references
        )
        if expected_hit:
            continue
        if _citation_supports(answer.answer, blob):
            relevant_extra.append(filename)
        else:
            irrelevant.append(filename)
    cited = len(grouped)
    return {
        "citation_relevant": not irrelevant,
        "expected_document_precision": len(set(grouped) & expected) / cited,
        "relevant_document_precision": (cited - len(irrelevant)) / cited,
        "irrelevant_document_rate": len(irrelevant) / cited,
        "irrelevant_documents": sorted(irrelevant),
        "relevant_extra_documents": sorted(relevant_extra),
    }


def _citation_supports(answer: str, excerpt: str) -> bool:
    plain = _MARKER.sub("", answer)
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", plain) if part.strip()]
    return any(claim_text_supported(sentence, excerpt) for sentence in sentences or [plain])


def _answer_detail(
    answer: GroundedAnswer | None,
    answer_latency_ms: float | None,
    error: str | None,
) -> dict[str, object]:
    if answer is None:
        return {
            "generated_answer": None,
            "insufficient_evidence": None,
            "inferences": [],
            "conflicts": [],
            "citations": [],
            "answer_latency_ms": answer_latency_ms,
            "error": error,
        }
    return {
        "generated_answer": answer.answer,
        "insufficient_evidence": answer.insufficient_evidence,
        "inferences": list(answer.inferences),
        "conflicts": [{"summary": item.summary, "markers": list(item.markers)} for item in answer.conflicts],
        "citations": [
            {
                "marker": item.marker,
                "filename": item.filename,
                "section": item.section,
                "page": item.page,
                "excerpt": item.excerpt,
            }
            for item in answer.citations
        ],
        "answer_latency_ms": answer_latency_ms,
        "error": error,
    }


def _result(
    checked: bool,
    ok: bool | None,
    stage: str | None,
    reason: str,
    detail: dict[str, object],
) -> dict[str, object]:
    payload = {
        "answer_checked": checked,
        "answer_ok": ok,
        "failure_stage": stage,
        "reason": reason,
        "correctness": detail.get("correctness"),
        "grounded": detail.get("grounded"),
        "citation_correct": detail.get("citation_correct"),
        "citation_complete": detail.get("citation_complete"),
        "unsupported_claim": detail.get("unsupported_claim"),
        "insufficient_evidence_ok": detail.get("insufficient_evidence_ok"),
        "conflict_detected": detail.get("conflict_detected"),
    }
    payload.update(detail)
    return payload
