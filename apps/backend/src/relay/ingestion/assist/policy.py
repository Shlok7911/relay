"""Which columns may be sent for mapping assistance.

Eligibility is pure. It does not call a model, read a database, or hash context.
Job status is not an input: a committing or committed job is rejected by the
assist service, which is a later milestone.

Exclusion precedence, first match wins:

1. ``unclassified_sheet`` when the sheet has no classified entity.
2. ``high_deterministic`` when any distinct map candidate is in the high band.
   A second, lower candidate does not make the column eligible. A high-band
   field stays out of the assist request.
3. ``severe_exact`` when a custom candidate records an exact header synonym
   that the mapping engine kept custom because the inferred type strongly
   contradicts the canonical field. That fact is read from the engine's
   existing explanation lines, so this module does not copy the type table.
4. ``single_deterministic_map`` when exactly one distinct canonical field was
   suggested below the high band.
5. ``confirmed_mapping`` when the current draft already has a decision.
   A draft decision outranks a saved-profile decision for the same column.
6. ``saved_mapping`` when the attached active profile has a decision.
7. Eligible otherwise: no map candidate, or two or more distinct map fields
   below the high band.

``decision`` is set only for ``saved_mapping`` and ``confirmed_mapping``.
Other exclusions leave it null so a later edit of an unrelated confirmed
column does not change the context document.

``cap_relay_rank`` limits a Relay rank. Model confidence is not an argument
and is never used as that rank. The evidence formula that chooses a rank
below the cap belongs to validation, not to this module.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from relay.schemas.mapping import HIGH_BAND_MIN, Disposition, FieldSuggestion

UNCLASSIFIED_SHEET = "unclassified_sheet"
HIGH_DETERMINISTIC = "high_deterministic"
SEVERE_EXACT = "severe_exact"
SINGLE_DETERMINISTIC_MAP = "single_deterministic_map"
CONFIRMED_MAPPING = "confirmed_mapping"
SAVED_MAPPING = "saved_mapping"

RELAY_RANK_CAP = 0.85
ASSIST_REVIEW_REQUIRED = True

_EXACT_SYNONYM = "exact normalized synonym for "
_SEVERE_CONTRADICTION = "strongly contradict"
_DECISION_EXCLUSIONS = frozenset({CONFIRMED_MAPPING, SAVED_MAPPING})


@dataclass(frozen=True)
class DeterministicCandidate:
    disposition: str
    canonical_field: str | None
    confidence: float
    explanation: tuple[str, ...] = ()


@dataclass(frozen=True)
class MappingDecision:
    """A saved or draft decision that can exclude a column."""

    scope: str
    disposition: str
    canonical_field: str | None

    def to_document(self) -> dict[str, str | None]:
        return {
            "canonical_field": self.canonical_field,
            "disposition": self.disposition,
            "scope": self.scope,
        }


@dataclass(frozen=True)
class DeterministicSnapshot:
    disposition: str
    canonical_field: str | None
    confidence: float


@dataclass(frozen=True)
class ColumnEligibility:
    eligible: bool
    exclusion: str | None
    decision: MappingDecision | None


def cap_relay_rank(rank: float) -> float:
    """Return a Relay rank that cannot enter the high band.

    ``rank`` is Relay evidence. Model confidence is not accepted here.
    """

    if rank < 0 or rank > 1:
        raise ValueError("rank must be between 0 and 1")
    return min(rank, RELAY_RANK_CAP)


def candidate_from_suggestion(suggestion: FieldSuggestion) -> DeterministicCandidate:
    return DeterministicCandidate(
        disposition=suggestion.disposition.value,
        canonical_field=suggestion.canonical_field,
        confidence=suggestion.confidence,
        explanation=tuple(suggestion.explanation),
    )


def summarize_deterministic(
    candidates: Sequence[DeterministicCandidate],
) -> DeterministicSnapshot:
    """Pick one stable deterministic description for the context document.

    Highest confidence wins. Ties break on canonical field, then disposition.
    A candidate with no field sorts after a named field. An empty candidate
    list is recorded as a custom column at rank 0.
    """

    if not candidates:
        return DeterministicSnapshot(Disposition.CUSTOM.value, None, 0.0)
    chosen = min(
        candidates,
        key=lambda candidate: (
            -candidate.confidence,
            candidate.canonical_field is None,
            candidate.canonical_field or "",
            candidate.disposition,
        ),
    )
    return DeterministicSnapshot(
        chosen.disposition,
        chosen.canonical_field,
        chosen.confidence,
    )


def classify_column(
    *,
    classified_entity: str | None,
    candidates: Sequence[DeterministicCandidate],
    draft_decision: MappingDecision | None = None,
    saved_decision: MappingDecision | None = None,
) -> ColumnEligibility:
    """Return whether one column may be sent, and the stable exclusion reason."""

    if classified_entity is None or not classified_entity.strip():
        return _excluded(UNCLASSIFIED_SHEET)

    distinct = _distinct_maps(candidates)
    if any(confidence >= HIGH_BAND_MIN for confidence in distinct.values()):
        return _excluded(HIGH_DETERMINISTIC)
    if _is_severe_exact(candidates):
        return _excluded(SEVERE_EXACT)
    if len(distinct) == 1:
        return _excluded(SINGLE_DETERMINISTIC_MAP)
    if draft_decision is not None:
        return _excluded(CONFIRMED_MAPPING, draft_decision)
    if saved_decision is not None:
        return _excluded(SAVED_MAPPING, saved_decision)
    return ColumnEligibility(eligible=True, exclusion=None, decision=None)


def _excluded(
    reason: str,
    decision: MappingDecision | None = None,
) -> ColumnEligibility:
    if reason in _DECISION_EXCLUSIONS and decision is None:
        raise ValueError(f"{reason} requires a mapping decision")
    if reason not in _DECISION_EXCLUSIONS:
        decision = None
    return ColumnEligibility(eligible=False, exclusion=reason, decision=decision)


def _distinct_maps(candidates: Sequence[DeterministicCandidate]) -> dict[str, float]:
    found: dict[str, float] = {}
    for candidate in candidates:
        if candidate.disposition != Disposition.MAP.value or not candidate.canonical_field:
            continue
        current = found.get(candidate.canonical_field)
        if current is None or candidate.confidence > current:
            found[candidate.canonical_field] = candidate.confidence
    return found


def _is_severe_exact(candidates: Sequence[DeterministicCandidate]) -> bool:
    for candidate in candidates:
        if candidate.disposition != Disposition.CUSTOM.value:
            continue
        exact = any(_EXACT_SYNONYM in line for line in candidate.explanation)
        severe = any(_SEVERE_CONTRADICTION in line for line in candidate.explanation)
        if exact and severe:
            return True
    return False
