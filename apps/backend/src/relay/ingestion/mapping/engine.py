"""Deterministic field suggestions.

Relationship checks, including manager cycles and department leadership, are
a later stage. This module only assigns source columns to canonical fields.

``confidence`` is a rank for ordering and review. It is not a probability,
and a high rank does not confirm the mapping or skip validation.

An exact header synonym starts at ``EXACT_RANK``. That advantage is kept when
the column has no inferred type or the inferred type agrees with the canonical
field. A conflicting inferred type lowers the rank out of the high band.
A strongly contradictory inferred type is preserved as a custom attribute
instead of being coerced into the canonical field.
"""

from dataclasses import dataclass
from enum import Enum

from relay.registry.catalog import get_registry
from relay.registry.names import STOP_TOKENS, name_tokens, normalize_name
from relay.registry.types import (
    CanonicalEntity,
    CanonicalField,
    FieldType,
    IdentifierRole,
    Registry,
)
from relay.schemas.mapping import (
    MEDIUM_BAND_MIN,
    ColumnProfile,
    Disposition,
    FieldSuggestion,
    RelationshipCandidate,
    SheetProfile,
    band_for,
)

EXACT_RANK = 0.95
HIGH_CAP = 0.99
TOKEN_MIN_JACCARD = 0.67
TOKEN_CAP = 0.85
IDENTIFIER_PROFILE_RANK = 0.70
REFERENCE_PROFILE_RANK = 0.78
AMBIGUOUS_REFERENCE_RANK = 0.45
CUSTOM_RANK = 0.20
STRONG_IDENTIFIER_DELTA = 0.03
WEAK_IDENTIFIER_DELTA = 0.04
REFERENCE_DELTA = 0.02
TYPE_DELTA = 0.03
TYPE_CONFLICT_PENALTY = 0.30
MIN_REFERENCE_COVERAGE = 0.8
MIN_REFERENCE_OVERLAP = 3


class _TypeFit(Enum):
    UNKNOWN = "unknown"
    COMPATIBLE = "compatible"
    CONFLICT = "conflict"
    SEVERE = "severe"


@dataclass
class _Draft:
    source_field: str
    ordinal: int
    canonical_field: str | None
    confidence: float
    explanation: list[str]
    transform: str | None
    disposition: Disposition

    def to_suggestion(self, entity_key: str | None) -> FieldSuggestion:
        return FieldSuggestion(
            source_field=self.source_field,
            canonical_entity=entity_key,
            canonical_field=self.canonical_field,
            confidence=self.confidence,
            review_band=band_for(self.confidence),
            explanation=self.explanation,
            transform=self.transform,
            disposition=self.disposition,
        )


def suggest_mappings(
    sheet_profile: SheetProfile,
    registry: Registry | None = None,
) -> list[FieldSuggestion]:
    active = registry or get_registry()
    entity, missing_reason = _classified_entity(sheet_profile, active)
    if entity is None:
        return _preserve_all(sheet_profile, None, missing_reason)

    drafts: list[_Draft] = []
    index = _synonym_index(entity)
    for column in sheet_profile.columns:
        drafts.extend(_suggest_column(column, entity, index, sheet_profile, active))
    drafts.sort(
        key=lambda draft: (
            -draft.confidence,
            draft.ordinal,
            draft.source_field,
            draft.canonical_field or "",
        )
    )
    return [draft.to_suggestion(entity.key) for draft in drafts]


def canonical_type_fit(column: ColumnProfile, field: CanonicalField) -> str:
    """Return the suggester's type fit for one column and canonical field.

    Values are ``unknown``, ``compatible``, ``conflict``, and ``severe``.
    Suggestion ranks are unchanged.
    """

    return _type_fit(column, field)[0].value


def _classified_entity(
    sheet: SheetProfile,
    registry: Registry,
) -> tuple[CanonicalEntity | None, str]:
    if not sheet.classified_entity:
        return None, "sheet entity is unassigned"
    for entity in registry.entities:
        if entity.key == sheet.classified_entity:
            return entity, ""
    return None, f"classified entity {sheet.classified_entity!r} is not in the registry"


def _suggest_column(
    column: ColumnProfile,
    entity: CanonicalEntity,
    index: dict[str, CanonicalField],
    sheet: SheetProfile,
    registry: Registry,
) -> list[_Draft]:
    blocked_reason = _identifier_block_reason(column, index)
    exact = None if blocked_reason else index.get(normalize_name(column.source_name))
    if exact is not None:
        return [_exact_draft(column, exact, sheet)]

    drafts = _token_drafts(column, entity)
    drafts.extend(_reference_drafts(column, entity, sheet, registry))
    identifier = _identifier_draft(column, entity, sheet)
    if identifier is not None:
        drafts.append(identifier)
    merged = _merge(drafts)
    if merged:
        return merged

    reasons = []
    if blocked_reason:
        reasons.append(blocked_reason)
    reasons.append("no canonical synonym or profile support; preserve as custom attribute")
    return [_custom_draft(column, reasons)]


def _exact_draft(
    column: ColumnProfile,
    field: CanonicalField,
    sheet: SheetProfile,
) -> _Draft:
    rank = EXACT_RANK
    reasons = [f"exact normalized synonym for {field.name}"]
    distinct_ratio = _distinct_ratio(column, sheet)
    null_ratio = _null_ratio(column, sheet)
    if field.identifier_role == IdentifierRole.PRIMARY:
        if _strong_identifier(distinct_ratio, null_ratio):
            rank += STRONG_IDENTIFIER_DELTA
            reasons.append(
                "distinct ratio "
                f"{distinct_ratio:.2f} and null ratio {null_ratio:.2f} support an identifier"
            )
        elif distinct_ratio is not None and distinct_ratio < 0.5:
            rank -= WEAK_IDENTIFIER_DELTA
            reasons.append(f"distinct ratio {distinct_ratio:.2f} is weak for an identifier")
    if field.data_type == FieldType.REF:
        candidate = _best_candidate(column, sheet)
        if candidate is not None:
            rank += REFERENCE_DELTA
            reasons.append(_overlap_reason(candidate))
    fit, type_reasons = _type_fit(column, field)
    sample_lines = _sample_reasons(column, field)
    if _samples_conflict(sample_lines) and fit in {_TypeFit.UNKNOWN, _TypeFit.COMPATIBLE}:
        fit = _TypeFit.CONFLICT
        type_reasons = [
            *sample_lines,
            (
                f"sample values conflict with canonical type {field.data_type.value}; "
                "review required"
            ),
        ]
        sample_lines = []
    if fit is _TypeFit.SEVERE:
        return _custom_draft(
            column,
            [
                *reasons,
                *type_reasons,
                (
                    "preserved as a custom attribute because the inferred type "
                    "strongly contradicts the canonical field"
                ),
            ],
        )
    if fit is _TypeFit.COMPATIBLE:
        rank += TYPE_DELTA
    elif fit is _TypeFit.CONFLICT:
        rank -= TYPE_CONFLICT_PENALTY
    reasons.extend(type_reasons)
    reasons.extend(sample_lines)
    reasons.extend(_range_reasons(column))
    rank = min(HIGH_CAP, max(0.0, rank))
    transform = None if fit is _TypeFit.CONFLICT else _transform_for(field, column)
    if transform is not None:
        reasons.append(f"suggested transform {transform}")
    return _Draft(
        source_field=column.source_name,
        ordinal=column.ordinal,
        canonical_field=field.name,
        confidence=rank,
        explanation=reasons,
        transform=transform,
        disposition=Disposition.MAP,
    )


def _token_drafts(column: ColumnProfile, entity: CanonicalEntity) -> list[_Draft]:
    source_tokens = name_tokens(column.source_name) - STOP_TOKENS
    if not source_tokens:
        return []
    drafts: list[_Draft] = []
    for field in entity.fields:
        if _blocks_identifier(column, field):
            continue
        score, label = _best_token_score(source_tokens, field)
        if score < TOKEN_MIN_JACCARD:
            continue
        raw_rank = min(TOKEN_CAP, 0.60 + 0.25 * score)
        reasons = [f"shared name tokens with {label}; not an exact synonym"]
        type_delta, type_reasons = _type_adjustment(column, field)
        adjusted = raw_rank + type_delta
        if adjusted < MEDIUM_BAND_MIN:
            continue
        rank = min(TOKEN_CAP, adjusted)
        reasons.extend(type_reasons)
        reasons.extend(_sample_reasons(column, field))
        transform = _transform_for(field, column)
        if transform is not None:
            reasons.append(f"suggested transform {transform}")
        drafts.append(
            _Draft(
                source_field=column.source_name,
                ordinal=column.ordinal,
                canonical_field=field.name,
                confidence=rank,
                explanation=reasons,
                transform=transform,
                disposition=Disposition.MAP,
            )
        )
    return drafts


def _reference_drafts(
    column: ColumnProfile,
    entity: CanonicalEntity,
    sheet: SheetProfile,
    registry: Registry,
) -> list[_Draft]:
    drafts: list[_Draft] = []
    for candidate in sheet.relationship_candidates:
        if not _candidate_supports(column, candidate):
            continue
        targets = _entities_for_identifier(candidate.right_column, registry)
        for target in targets:
            refs = [
                field
                for field in entity.fields
                if field.data_type == FieldType.REF and field.ref_target == target
            ]
            if len(refs) == 1:
                field = refs[0]
                drafts.append(
                    _Draft(
                        source_field=column.source_name,
                        ordinal=column.ordinal,
                        canonical_field=field.name,
                        confidence=REFERENCE_PROFILE_RANK,
                        explanation=[
                            _overlap_reason(candidate),
                            f"the overlapping column matches the {target} identifier",
                        ],
                        transform=None,
                        disposition=Disposition.MAP,
                    )
                )
            elif len(refs) > 1:
                for field in refs:
                    drafts.append(
                        _Draft(
                            source_field=column.source_name,
                            ordinal=column.ordinal,
                            canonical_field=field.name,
                            confidence=AMBIGUOUS_REFERENCE_RANK,
                            explanation=[
                                _overlap_reason(candidate),
                                f"overlap matches more than one {target} reference; review required",
                            ],
                            transform=None,
                            disposition=Disposition.MAP,
                        )
                    )
    return drafts


def _identifier_draft(
    column: ColumnProfile,
    entity: CanonicalEntity,
    sheet: SheetProfile,
) -> _Draft | None:
    try:
        primary = entity.primary_field()
    except KeyError:
        return None
    if _blocks_identifier(column, primary):
        return None
    if "identifier" not in column.pattern_tags:
        return None
    distinct_ratio = _distinct_ratio(column, sheet)
    null_ratio = _null_ratio(column, sheet)
    if not _strong_identifier(distinct_ratio, null_ratio):
        return None
    return _Draft(
        source_field=column.source_name,
        ordinal=column.ordinal,
        canonical_field=primary.name,
        confidence=IDENTIFIER_PROFILE_RANK,
        explanation=[
            "values look identifier-like, with high uniqueness and few nulls",
            "no exact synonym; review this identifier suggestion",
        ],
        transform=None,
        disposition=Disposition.MAP,
    )


def _custom_draft(column: ColumnProfile, reasons: list[str]) -> _Draft:
    return _Draft(
        source_field=column.source_name,
        ordinal=column.ordinal,
        canonical_field=None,
        confidence=CUSTOM_RANK,
        explanation=reasons,
        transform=None,
        disposition=Disposition.CUSTOM,
    )


def _preserve_all(sheet: SheetProfile, entity_key: str | None, reason: str) -> list[FieldSuggestion]:
    drafts = [
        _custom_draft(
            column,
            [reason, "preserve the column as a custom attribute"],
        )
        for column in sheet.columns
    ]
    drafts.sort(key=lambda draft: (draft.ordinal, draft.source_field))
    return [draft.to_suggestion(entity_key) for draft in drafts]


def _synonym_index(entity: CanonicalEntity) -> dict[str, CanonicalField]:
    index: dict[str, CanonicalField] = {}
    for field in entity.fields:
        for label in (field.name, *field.synonyms):
            index[normalize_name(label)] = field
    return index


def _identifier_block_reason(
    column: ColumnProfile,
    index: dict[str, CanonicalField],
) -> str | None:
    field = index.get(normalize_name(column.source_name))
    if field is None or not _blocks_identifier(column, field):
        return None
    if _looks_like_currency(column):
        return "column looks like currency and was not used as an identifier"
    return "column looks like a date and was not used as an identifier"


def _blocks_identifier(column: ColumnProfile, field: CanonicalField) -> bool:
    if field.identifier_role != IdentifierRole.PRIMARY:
        return False
    return _looks_like_date(column) or _looks_like_currency(column)


def _looks_like_date(column: ColumnProfile) -> bool:
    return column.inferred_type in {"date", "datetime"} or bool(column.date_formats)


def _looks_like_currency(column: ColumnProfile) -> bool:
    return bool(column.currencies) or "currency" in column.pattern_tags or column.inferred_type == "currency"


def _best_token_score(source_tokens: frozenset[str], field: CanonicalField) -> tuple[float, str]:
    best = 0.0
    label = field.name
    for candidate in (field.name, *field.synonyms):
        tokens = name_tokens(candidate) - STOP_TOKENS
        if not tokens:
            continue
        score = len(source_tokens & tokens) / len(source_tokens | tokens)
        if score > best:
            best = score
            label = candidate
    return best, label


def _candidate_supports(column: ColumnProfile, candidate: RelationshipCandidate) -> bool:
    return (
        candidate.left_column == column.source_name
        and candidate.kind == "identifier_reference"
        and candidate.left_coverage >= MIN_REFERENCE_COVERAGE
        and candidate.overlap_count >= MIN_REFERENCE_OVERLAP
    )


def _best_candidate(column: ColumnProfile, sheet: SheetProfile) -> RelationshipCandidate | None:
    matches = [
        candidate
        for candidate in sheet.relationship_candidates
        if _candidate_supports(column, candidate)
    ]
    if not matches:
        return None
    return max(matches, key=lambda candidate: candidate.left_coverage)


def _entities_for_identifier(column_name: str, registry: Registry) -> list[str]:
    normalized = normalize_name(column_name)
    found: list[str] = []
    for entity in registry.entities:
        primary = entity.primary_field()
        labels = {normalize_name(primary.name), *(normalize_name(item) for item in primary.synonyms)}
        if normalized in labels:
            found.append(entity.key)
    return found


def _strong_identifier(distinct_ratio: float | None, null_ratio: float | None) -> bool:
    if distinct_ratio is None or null_ratio is None:
        return False
    return distinct_ratio >= 0.9 and null_ratio <= 0.1


def _distinct_ratio(column: ColumnProfile, sheet: SheetProfile) -> float | None:
    if column.distinct_ratio is not None:
        return column.distinct_ratio
    if column.distinct_count is not None and sheet.row_count:
        return column.distinct_count / sheet.row_count
    return None


def _null_ratio(column: ColumnProfile, sheet: SheetProfile) -> float | None:
    if column.null_ratio is not None:
        return column.null_ratio
    if column.null_count is not None and sheet.row_count:
        return column.null_count / sheet.row_count
    return None


def _type_adjustment(column: ColumnProfile, field: CanonicalField) -> tuple[float, list[str]]:
    """Small rank nudge for non-exact token matches.

    Exact synonyms use ``_type_fit`` instead, so a contradictory column can
    leave the high band or be kept as a custom attribute.
    """

    if _looks_like_date(column):
        if field.data_type in {FieldType.DATE, FieldType.DATETIME}:
            return TYPE_DELTA, ["date values agree with the canonical field"]
        return -TYPE_DELTA, [f"inferred date values disagree with {field.data_type.value}"]
    if _looks_like_currency(column):
        if field.data_type == FieldType.DECIMAL:
            return TYPE_DELTA, ["currency values agree with a decimal field"]
        return -TYPE_DELTA, [f"currency values disagree with {field.data_type.value}"]
    if column.inferred_type == "boolean":
        if field.data_type == FieldType.BOOLEAN:
            return TYPE_DELTA, ["boolean values agree with the canonical field"]
        return -TYPE_DELTA, [f"boolean values disagree with {field.data_type.value}"]
    return 0.0, []


def _type_fit(column: ColumnProfile, field: CanonicalField) -> tuple[_TypeFit, list[str]]:
    observed = _observed_kind(column)
    if observed is None:
        return _TypeFit.UNKNOWN, []
    expected = field.data_type
    if (observed, expected) in _COMPATIBLE_TYPES:
        return _TypeFit.COMPATIBLE, [_agreement_reason(observed)]
    if (observed, expected) in _REVIEWABLE_CONFLICTS:
        return _TypeFit.CONFLICT, [
            (
                f"inferred {observed} values conflict with canonical type {expected.value}; "
                "review required"
            )
        ]
    return _TypeFit.SEVERE, [
        f"inferred {observed} values strongly contradict canonical type {expected.value}"
    ]


def _observed_kind(column: ColumnProfile) -> str | None:
    if _looks_like_date(column):
        return "date"
    if _looks_like_currency(column):
        return "currency"
    if column.inferred_type == "decimal":
        return "decimal"
    if column.inferred_type == "boolean":
        return "boolean"
    if column.inferred_type == "string":
        return "string"
    return None


def _agreement_reason(observed: str) -> str:
    if observed == "date":
        return "inferred date values agree with the canonical field"
    if observed == "currency":
        return "currency values agree with a decimal field"
    if observed == "boolean":
        return "boolean values agree with the canonical field"
    if observed == "decimal":
        return "inferred decimal values agree with the canonical field"
    return "inferred string values agree with the canonical field"


# Pairs where the inferred values can be stored as the canonical type.
_COMPATIBLE_TYPES = {
    ("date", FieldType.DATE),
    ("date", FieldType.DATETIME),
    ("currency", FieldType.DECIMAL),
    ("decimal", FieldType.DECIMAL),
    ("boolean", FieldType.BOOLEAN),
    ("string", FieldType.STRING),
    ("string", FieldType.ENUM),
    ("string", FieldType.REF),
}

# Header matches that still need a person. The values might be unparsed text
# or numeric codes, so the column stays a mapping suggestion below high rank.
_REVIEWABLE_CONFLICTS = {
    ("string", FieldType.DATE),
    ("string", FieldType.DATETIME),
    ("string", FieldType.DECIMAL),
    ("string", FieldType.BOOLEAN),
    ("decimal", FieldType.STRING),
    ("decimal", FieldType.ENUM),
    ("decimal", FieldType.REF),
}


def _samples_conflict(lines: list[str]) -> bool:
    return any("fall outside" in line for line in lines)


def _sample_reasons(column: ColumnProfile, field: CanonicalField) -> list[str]:
    if field.data_type != FieldType.ENUM or not column.sample_values:
        return []
    allowed = {value.casefold() for value in field.enum_values}
    seen = [value.strip() for value in column.sample_values if value.strip()]
    if not seen:
        return []
    if all(value.casefold() in allowed for value in seen):
        return ["sample values match the canonical enum"]
    return ["sample values fall outside the canonical enum"]


def _range_reasons(column: ColumnProfile) -> list[str]:
    if column.min_value is None or column.max_value is None:
        return []
    return [f"observed values span {column.min_value} to {column.max_value}"]


def _overlap_reason(candidate: RelationshipCandidate) -> str:
    return (
        f"value overlap with {candidate.right_column} "
        f"(left coverage {candidate.left_coverage:.2f})"
    )


def _transform_for(field: CanonicalField, column: ColumnProfile) -> str | None:
    if field.data_type in {FieldType.DATE, FieldType.DATETIME} and len(column.date_formats) == 1:
        date_format = next(iter(column.date_formats))
        prefix = "date" if field.data_type == FieldType.DATE else "datetime"
        return f"{prefix}:{date_format}"
    if field.data_type == FieldType.DECIMAL and (
        column.currencies or "currency" in column.pattern_tags
    ):
        return "currency"
    if field.data_type == FieldType.BOOLEAN:
        return "boolean"
    if field.data_type == FieldType.ENUM:
        return "enum"
    return None


def _merge(drafts: list[_Draft]) -> list[_Draft]:
    merged: dict[tuple[str, str | None, Disposition], _Draft] = {}
    for draft in drafts:
        key = (draft.source_field, draft.canonical_field, draft.disposition)
        current = merged.get(key)
        if current is None:
            merged[key] = draft
            continue
        if draft.confidence > current.confidence:
            explanation = _union(draft.explanation, current.explanation)
            merged[key] = _Draft(
                source_field=draft.source_field,
                ordinal=draft.ordinal,
                canonical_field=draft.canonical_field,
                confidence=draft.confidence,
                explanation=explanation,
                transform=draft.transform or current.transform,
                disposition=draft.disposition,
            )
        else:
            current.explanation = _union(current.explanation, draft.explanation)
            if current.transform is None:
                current.transform = draft.transform
    return list(merged.values())


def _union(primary: list[str], extra: list[str]) -> list[str]:
    combined = list(primary)
    for line in extra:
        if line not in combined:
            combined.append(line)
    return combined
