"""Validate model proposals against the registry and the assist context.

A proposal that passes is still unconfirmed. A deterministic map that already
claims a field keeps that suggestion unchanged and records the assisted
proposal as ``disposition=custom`` with reason ``canonical_field_claimed``.
That proposal cannot establish ``origin=llm``. Two assisted proposals for a
field nobody else claims both stay, and Relay sets ``conflicts_with``. The
model cannot supply that list. Confirmation still rejects mapping one field
twice.

Relay's evidence rank is chosen
from type fit and enum samples. Model confidence is only a gate: below 0.55
the proposal is dropped, and it is never copied into the rank.

Ranks from the approved plan, then passed through ``cap_relay_rank``:

- compatible or unknown type fit: 0.72
- enum samples all inside the canonical enum: 0.80
- reviewable type conflict, or enum samples outside the enum: 0.45
- severe type fit, unknown field, or model confidence below 0.55: no rank

Enum samples are read from the column profile held beside the hashed context.
They are the same case-insensitive check the mapping engine already uses.
When a column has no usable samples, the 0.80 rank is not used.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace

from relay.ingestion.assist.context import AssistContext
from relay.ingestion.assist.fingerprint import (
    PrimarySuggestion,
    ProfileHandoff,
    column_context_matches,
)
from relay.ingestion.assist.policy import ASSIST_REVIEW_REQUIRED, cap_relay_rank
from relay.ingestion.assist.schema import LlmColumnSuggestion, LlmMappingResponse
from relay.ingestion.mapping.engine import canonical_type_fit
from relay.registry.catalog import get_registry
from relay.registry.types import CanonicalField, FieldType, Registry
from relay.schemas.mapping import ColumnProfile

MODEL_CONFIDENCE_FLOOR = 0.55
COMPATIBLE_EVIDENCE_RANK = 0.72
ENUM_MATCH_EVIDENCE_RANK = 0.80
WEAK_EVIDENCE_RANK = 0.45

DUPLICATE_PROPOSAL = "duplicate_proposal"
CANONICAL_FIELD_CLAIMED = "canonical_field_claimed"
UNKNOWN_SHEET = "unknown_sheet"
UNKNOWN_COLUMN = "unknown_column"
INELIGIBLE = "ineligible"
STALE = "stale"
UNKNOWN_ENTITY = "unknown_entity"
UNKNOWN_FIELD = "unknown_field"
INCOMPATIBLE_TYPE = "incompatible_type"
INVALID_ALTERNATIVE = "invalid_alternative"
LOW_MODEL_CONFIDENCE = "low_model_confidence"
NOT_A_PROPOSAL = "not_a_proposal"


@dataclass(frozen=True)
class ValidatedAlternative:
    canonical_field: str
    reason: str


@dataclass(frozen=True)
class ValidatedProposal:
    """A reviewable proposal. It is not a confirmed mapping."""

    sheet_name: str
    source_field: str
    canonical_entity: str
    canonical_field: str
    suggestion_type: str
    model_confidence: float
    relay_rank: float
    review_required: bool
    type_fit: str
    disposition: str
    reason: str | None
    conflicts_with: tuple[str, ...]
    llm_origin_allowed: bool
    alternatives: tuple[ValidatedAlternative, ...]


@dataclass(frozen=True)
class RejectedProposal:
    sheet_name: str
    source_field: str
    code: str


@dataclass(frozen=True)
class ValidationResult:
    proposals: tuple[ValidatedProposal, ...]
    rejected: tuple[RejectedProposal, ...]


def evidence_rank(
    *,
    type_fit: str,
    enum_samples: str,
    model_confidence: float,
) -> float | None:
    """Return Relay's rank, or null when the proposal must be dropped.

    ``model_confidence`` does not change the returned number. It only decides
    whether there is enough model support to keep the proposal.
    """

    if model_confidence < MODEL_CONFIDENCE_FLOOR:
        return None
    if type_fit == "severe":
        return None
    if type_fit == "conflict" or enum_samples == "outside":
        rank = WEAK_EVIDENCE_RANK
    elif enum_samples == "match":
        rank = ENUM_MATCH_EVIDENCE_RANK
    elif type_fit in {"compatible", "unknown"}:
        rank = COMPATIBLE_EVIDENCE_RANK
    else:
        return None
    return cap_relay_rank(rank)


def validate_suggestions(
    response: LlmMappingResponse,
    *,
    current: AssistContext,
    original: AssistContext | None = None,
    handoff: ProfileHandoff | None = None,
    registry: Registry | None = None,
) -> ValidationResult:
    """Accept reviewable proposals and reject everything else.

    ``original`` is the context whose column hashes were stored for the
    proposal. When it is omitted, ``current`` is that context.
    """

    baseline = original or current
    active = registry or get_registry()
    proof = handoff or _inert_handoff()
    blocked = _batch_blocks(response.suggestions)
    proposals: list[ValidatedProposal] = []
    rejected: list[RejectedProposal] = []
    for suggestion in response.suggestions:
        code = blocked.get((suggestion.sheet_name, suggestion.source_field))
        if code is None:
            code = _reject_code(suggestion, current, baseline, proof, active)
        if code is not None:
            rejected.append(
                RejectedProposal(suggestion.sheet_name, suggestion.source_field, code)
            )
            continue
        proposals.append(_proposal(suggestion, current, active))
    _mark_assisted_collisions(proposals)
    proposals.sort(key=lambda item: (item.sheet_name, item.source_field))
    rejected.sort(key=lambda item: (item.sheet_name, item.source_field, item.code))
    return ValidationResult(tuple(proposals), tuple(rejected))


def _proposal(
    suggestion: LlmColumnSuggestion,
    current: AssistContext,
    registry: Registry,
) -> ValidatedProposal:
    binding = current.binding(suggestion.sheet_name, suggestion.source_field)
    if binding is None or suggestion.canonical_field is None:
        raise ValueError("a rejected suggestion was offered as a proposal")
    entity_key = binding.document["classified_entity"]
    entity = registry.entity_for(entity_key)
    field = entity.field_for(suggestion.canonical_field)
    fit = canonical_type_fit(binding.profile, field)
    samples = _enum_samples(binding.profile, field)
    rank = evidence_rank(
        type_fit=fit,
        enum_samples=samples,
        model_confidence=suggestion.model_confidence,
    )
    if rank is None:
        raise ValueError("a dropped suggestion was offered as a proposal")
    claimed = suggestion.canonical_field in _deterministic_claims(current, suggestion.sheet_name)
    return ValidatedProposal(
        sheet_name=suggestion.sheet_name,
        source_field=suggestion.source_field,
        canonical_entity=entity_key,
        canonical_field=suggestion.canonical_field,
        suggestion_type=suggestion.suggestion_type,
        model_confidence=suggestion.model_confidence,
        relay_rank=rank,
        review_required=ASSIST_REVIEW_REQUIRED,
        type_fit=fit,
        disposition="custom" if claimed else "map",
        reason=CANONICAL_FIELD_CLAIMED if claimed else None,
        conflicts_with=(),
        llm_origin_allowed=not claimed,
        alternatives=tuple(
            ValidatedAlternative(item.canonical_field, item.reason) for item in suggestion.alternatives
        ),
    )


def _reject_code(
    suggestion: LlmColumnSuggestion,
    current: AssistContext,
    original: AssistContext,
    handoff: ProfileHandoff,
    registry: Registry,
) -> str | None:
    if suggestion.suggestion_type == "none":
        return NOT_A_PROPOSAL
    sheet_known = any(
        column.document["sheet_name"] == suggestion.sheet_name for column in current.columns
    )
    if not sheet_known:
        return UNKNOWN_SHEET
    binding = current.binding(suggestion.sheet_name, suggestion.source_field)
    if binding is None:
        return UNKNOWN_COLUMN
    if not binding.eligibility.eligible:
        return INELIGIBLE
    if not _fresh(suggestion, binding, original, handoff):
        return STALE
    entity_key = binding.document["classified_entity"]
    if not isinstance(entity_key, str):
        return UNKNOWN_ENTITY
    try:
        entity = registry.entity_for(entity_key)
    except KeyError:
        return UNKNOWN_ENTITY
    try:
        field = entity.field_for(suggestion.canonical_field or "")
    except KeyError:
        return UNKNOWN_FIELD
    fit = canonical_type_fit(binding.profile, field)
    if fit == "severe":
        return INCOMPATIBLE_TYPE
    if _alternative_problem(suggestion, entity, binding.profile):
        return INVALID_ALTERNATIVE
    samples = _enum_samples(binding.profile, field)
    if evidence_rank(type_fit=fit, enum_samples=samples, model_confidence=suggestion.model_confidence) is None:
        return LOW_MODEL_CONFIDENCE
    return None


def _fresh(
    suggestion: LlmColumnSuggestion,
    binding,
    original: AssistContext,
    handoff: ProfileHandoff,
) -> bool:
    previous = original.binding(suggestion.sheet_name, suggestion.source_field)
    if previous is None or suggestion.canonical_field is None:
        return False
    return column_context_matches(
        previous.document,
        binding.document,
        stored_sha256=previous.sha256,
        primary=PrimarySuggestion("map", suggestion.canonical_field),
        handoff=handoff,
    )


def _alternative_problem(suggestion: LlmColumnSuggestion, entity, profile: ColumnProfile) -> bool:
    for alternative in suggestion.alternatives:
        try:
            field = entity.field_for(alternative.canonical_field)
        except KeyError:
            return True
        if field.name == suggestion.canonical_field:
            return True
        if canonical_type_fit(profile, field) == "severe":
            return True
    return False


def _enum_samples(column: ColumnProfile, field: CanonicalField) -> str:
    """Return ``match``, ``outside``, or ``none``.

    ``none`` means the field is not an enum or the profile has no usable
    sample. It is not treated as a match.
    """

    if field.data_type != FieldType.ENUM:
        return "none"
    seen = [value.strip() for value in column.sample_values if value.strip()]
    if not seen:
        return "none"
    allowed = {value.casefold() for value in field.enum_values}
    if all(value.casefold() in allowed for value in seen):
        return "match"
    return "outside"


def _deterministic_claims(current: AssistContext, sheet_name: str) -> set[str]:
    """Canonical fields a deterministic map already names on this sheet."""

    claimed: set[str] = set()
    for binding in current.columns:
        if binding.document["sheet_name"] != sheet_name:
            continue
        for candidate in binding.candidates:
            if candidate.disposition == "map" and candidate.canonical_field:
                claimed.add(candidate.canonical_field)
    return claimed


def _mark_assisted_collisions(proposals: list[ValidatedProposal]) -> None:
    """Point each unclaimed map proposal at the other columns that name its field.

    A proposal already held as ``canonical_field_claimed`` is not part of this
    set. The field is not otherwise unclaimed.
    """

    groups: dict[tuple[str, str], list[int]] = {}
    for index, proposal in enumerate(proposals):
        if proposal.disposition != "map":
            continue
        groups.setdefault((proposal.sheet_name, proposal.canonical_field), []).append(index)
    for indexes in groups.values():
        if len(indexes) < 2:
            continue
        names = [proposals[index].source_field for index in indexes]
        for index in indexes:
            others = tuple(sorted(name for name in names if name != proposals[index].source_field))
            proposals[index] = replace(proposals[index], conflicts_with=others)


def _batch_blocks(
    suggestions: list[LlmColumnSuggestion],
) -> Mapping[tuple[str, str], str]:
    counts: dict[tuple[str, str], int] = {}
    for suggestion in suggestions:
        key = (suggestion.sheet_name, suggestion.source_field)
        counts[key] = counts.get(key, 0) + 1
    blocked: dict[tuple[str, str], str] = {}
    for key, count in counts.items():
        if count > 1:
            blocked[key] = DUPLICATE_PROPOSAL
    return blocked


def _inert_handoff() -> ProfileHandoff:
    return ProfileHandoff(
        job_id="",
        workspace_id="",
        attached_profile_id=None,
        attached_status=None,
        attached_name=None,
        attached_workspace_id=None,
        verified_profile_id=None,
        verified_profile_version=None,
        verified_workspace_id=None,
        stored_profile_is_active=False,
    )
