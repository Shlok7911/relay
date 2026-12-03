"""Eligibility policy for mapping assistance. No model and no database."""

import pytest

from relay.ingestion.assist.policy import (
    ASSIST_REVIEW_REQUIRED,
    CONFIRMED_MAPPING,
    HIGH_DETERMINISTIC,
    RELAY_RANK_CAP,
    SAVED_MAPPING,
    SEVERE_EXACT,
    SINGLE_DETERMINISTIC_MAP,
    UNCLASSIFIED_SHEET,
    DeterministicCandidate,
    MappingDecision,
    cap_relay_rank,
    classify_column,
    summarize_deterministic,
)
from relay.ingestion.mapping import suggest_mappings
from relay.schemas.mapping import HIGH_BAND_MIN, ColumnProfile, Disposition, SheetProfile


def candidate(
    disposition: str,
    field: str | None,
    confidence: float,
    *explanation: str,
) -> DeterministicCandidate:
    return DeterministicCandidate(disposition, field, confidence, explanation)


def decision(scope: str, disposition: str = "map", field: str | None = "email") -> MappingDecision:
    return MappingDecision(scope, disposition, field)


def test_high_band_column_is_excluded_and_a_second_candidate_does_not_make_it_eligible():
    result = classify_column(
        classified_entity="employee",
        candidates=(
            candidate("map", "email", HIGH_BAND_MIN, "exact normalized synonym for email"),
            candidate("map", "full_name", 0.70, "shared name tokens"),
        ),
    )

    assert result.eligible is False
    assert result.exclusion == HIGH_DETERMINISTIC
    assert result.decision is None


def test_single_medium_and_low_maps_are_excluded():
    medium = classify_column(
        classified_entity="employee",
        candidates=(candidate("map", "department", 0.78, "value overlap"),),
    )
    low = classify_column(
        classified_entity="employee",
        candidates=(candidate("map", "employee_id", 0.45, "overlap matches more than one"),),
    )

    assert medium.exclusion == SINGLE_DETERMINISTIC_MAP
    assert low.exclusion == SINGLE_DETERMINISTIC_MAP
    assert medium.decision is None
    assert low.decision is None


def test_severe_exact_header_contradiction_is_excluded():
    result = classify_column(
        classified_entity="employee",
        candidates=(
            candidate(
                "custom",
                None,
                0.20,
                "exact normalized synonym for join_date",
                "inferred date values strongly contradict canonical type string",
                "preserved as a custom attribute because the inferred type strongly contradicts the canonical field",
            ),
        ),
    )

    assert result.eligible is False
    assert result.exclusion == SEVERE_EXACT
    assert result.decision is None


def test_engine_severe_contradiction_is_recognized_as_severe_exact():
    suggestions = suggest_mappings(
        SheetProfile(
            sheet_name="Source",
            classified_entity="employee",
            columns=[ColumnProfile(source_name="is_department_leader", inferred_type="date")],
        )
    )

    result = classify_column(
        classified_entity="employee",
        candidates=tuple(
            DeterministicCandidate(
                item.disposition.value,
                item.canonical_field,
                item.confidence,
                tuple(item.explanation),
            )
            for item in suggestions
            if item.source_field == "is_department_leader"
        ),
    )

    assert result.exclusion == SEVERE_EXACT


def test_unclassified_sheet_is_excluded_even_when_a_header_would_otherwise_match():
    missing = classify_column(
        classified_entity=None,
        candidates=(candidate("map", "email", 0.98, "exact normalized synonym for email"),),
    )
    blank = classify_column(classified_entity="  ", candidates=())

    assert missing.exclusion == UNCLASSIFIED_SHEET
    assert blank.exclusion == UNCLASSIFIED_SHEET
    assert missing.decision is None


def test_custom_column_with_no_deterministic_map_is_eligible():
    result = classify_column(
        classified_entity="employee",
        candidates=(candidate("custom", None, 0.20, "no canonical synonym or profile support"),),
    )

    assert result.eligible is True
    assert result.exclusion is None
    assert result.decision is None


def test_two_competing_maps_are_eligible_until_a_decision_excludes_them():
    competing = (
        candidate("map", "email", 0.70, "shared name tokens"),
        candidate("map", "full_name", 0.64, "shared name tokens"),
    )
    open_column = classify_column(classified_entity="employee", candidates=competing)
    saved = classify_column(
        classified_entity="employee",
        candidates=competing,
        saved_decision=decision("saved_profile", field="email"),
    )
    drafted = classify_column(
        classified_entity="employee",
        candidates=competing,
        draft_decision=decision("draft", field="full_name"),
        saved_decision=decision("saved_profile", field="email"),
    )

    assert open_column.eligible is True
    assert saved.exclusion == SAVED_MAPPING
    assert saved.decision is not None
    assert saved.decision.scope == "saved_profile"
    assert drafted.exclusion == CONFIRMED_MAPPING
    assert drafted.decision is not None
    assert drafted.decision.canonical_field == "full_name"


def test_active_profile_and_draft_decisions_exclude_an_otherwise_eligible_column():
    custom = (candidate("custom", None, 0.20, "no canonical synonym or profile support"),)
    saved = classify_column(
        classified_entity="vendor",
        candidates=custom,
        saved_decision=decision("saved_profile", disposition="custom", field=None),
    )
    drafted = classify_column(
        classified_entity="vendor",
        candidates=custom,
        draft_decision=decision("draft", disposition="ignore", field=None),
    )

    assert saved.eligible is False
    assert saved.exclusion == SAVED_MAPPING
    assert saved.decision is not None
    assert saved.decision.canonical_field is None
    assert drafted.exclusion == CONFIRMED_MAPPING


def test_missing_candidates_and_null_entity_have_stable_results():
    empty = classify_column(classified_entity="employee", candidates=())
    snapshot = summarize_deterministic(())

    assert empty.eligible is True
    assert snapshot.disposition == Disposition.CUSTOM.value
    assert snapshot.canonical_field is None
    assert snapshot.confidence == 0.0


def test_deterministic_snapshot_breaks_ties_by_field_then_disposition():
    snapshot = summarize_deterministic(
        (
            candidate("map", "full_name", 0.70),
            candidate("custom", None, 0.70),
            candidate("map", "email", 0.70),
        )
    )

    assert snapshot.canonical_field == "email"
    assert snapshot.disposition == "map"
    assert snapshot.confidence == 0.70


def test_relay_rank_cap_does_not_accept_model_confidence():
    assert RELAY_RANK_CAP == 0.85
    assert ASSIST_REVIEW_REQUIRED is True
    assert cap_relay_rank(0.72) == 0.72
    assert cap_relay_rank(0.99) == RELAY_RANK_CAP
    assert "model_confidence" not in cap_relay_rank.__code__.co_varnames
    with pytest.raises(ValueError):
        cap_relay_rank(-0.01)
