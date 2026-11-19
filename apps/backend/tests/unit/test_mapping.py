import pytest

from relay.ingestion.mapping import suggest_mappings
from relay.schemas.mapping import (
    HIGH_BAND_MIN,
    MEDIUM_BAND_MIN,
    ColumnProfile,
    Disposition,
    FieldSuggestion,
    RelationshipCandidate,
    ReviewBand,
    SheetProfile,
    band_for,
)


def column(name: str, ordinal: int = 0, **kwargs) -> ColumnProfile:
    return ColumnProfile(source_name=name, ordinal=ordinal, **kwargs)


def employee_sheet(*columns: ColumnProfile, candidates=()) -> SheetProfile:
    return SheetProfile(
        sheet_name="People",
        classified_entity="employee",
        columns=columns,
        relationship_candidates=candidates,
    )


def one(suggestions: list[FieldSuggestion], source: str, field: str | None) -> FieldSuggestion:
    matches = [
        suggestion
        for suggestion in suggestions
        if suggestion.source_field == source and suggestion.canonical_field == field
    ]
    assert len(matches) == 1
    return matches[0]


def test_confidence_is_a_review_rank_not_a_probability():
    description = FieldSuggestion.model_fields["confidence"].description

    assert description is not None
    assert "probability" in description
    assert "confirmed" not in FieldSuggestion.model_fields
    assert band_for(HIGH_BAND_MIN) == ReviewBand.HIGH
    assert band_for(HIGH_BAND_MIN - 0.001) == ReviewBand.MEDIUM
    assert band_for(MEDIUM_BAND_MIN) == ReviewBand.MEDIUM
    assert band_for(MEDIUM_BAND_MIN - 0.001) == ReviewBand.LOW


def test_employee_synonyms_map_and_unknown_columns_stay_custom():
    suggestions = suggest_mappings(
        employee_sheet(
            column("Staff Code", 0),
            column("employee_id", 1),
            column("emp_id", 2),
            column("personnel_number", 3),
            column("Grade", 4, sample_values=["L2", "L4"]),
            column("Grade Title", 5),
            column("Reporting To", 6),
            column("Org Unit", 7),
            column("Position", 8),
            column("Employment Status", 9),
            column("Department Head", 10),
            column("Favourite Snack", 11),
        )
    )

    identifier_names = ["Staff Code", "employee_id", "emp_id", "personnel_number"]
    for source in identifier_names:
        suggestion = one(suggestions, source, "employee_id")
        assert suggestion.disposition == Disposition.MAP
        assert suggestion.review_band == ReviewBand.HIGH
        assert suggestion.confidence >= HIGH_BAND_MIN
        assert any("synonym" in line.lower() for line in suggestion.explanation)

    grade = one(suggestions, "Grade", "job_level")
    assert grade.review_band == ReviewBand.HIGH
    assert grade.transform == "enum"
    assert any("sample values match" in line for line in grade.explanation)

    assert one(suggestions, "Grade Title", "job_level_title").review_band == ReviewBand.HIGH
    reporting = one(suggestions, "Reporting To", "manager_id")
    assert reporting.review_band == ReviewBand.HIGH
    assert reporting.canonical_entity == "employee"
    assert one(suggestions, "Org Unit", "department").canonical_field == "department"
    assert one(suggestions, "Position", "job_title").canonical_field == "job_title"
    assert one(suggestions, "Employment Status", "employment_status").transform == "enum"
    assert one(suggestions, "Department Head", "is_department_leader").transform == "boolean"

    unknown = one(suggestions, "Favourite Snack", None)
    assert unknown.disposition == Disposition.CUSTOM
    assert unknown.review_band == ReviewBand.LOW
    assert unknown.confidence < MEDIUM_BAND_MIN
    assert unknown.explanation
    assert unknown.canonical_entity == "employee"


def test_profile_orders_identifier_alternatives_inside_the_high_band():
    suggestions = suggest_mappings(
        employee_sheet(
            column("employee_id", 0, distinct_ratio=0.4, null_ratio=0.2),
            column("Staff Code", 1, distinct_ratio=1.0, null_ratio=0.0),
        )
    )
    identifiers = [
        suggestion for suggestion in suggestions if suggestion.canonical_field == "employee_id"
    ]

    assert [suggestion.source_field for suggestion in identifiers] == ["Staff Code", "employee_id"]
    assert identifiers[0].confidence > identifiers[1].confidence
    assert {suggestion.review_band for suggestion in identifiers} == {ReviewBand.HIGH}
    assert all(suggestion.explanation for suggestion in identifiers)
    assert any("distinct ratio" in line for line in identifiers[0].explanation)


def test_shared_tokens_stay_below_the_high_band():
    suggestions = suggest_mappings(employee_sheet(column("Department Name", inferred_type="string")))
    suggestion = one(suggestions, "Department Name", "department")

    assert suggestion.review_band == ReviewBand.MEDIUM
    assert MEDIUM_BAND_MIN <= suggestion.confidence < HIGH_BAND_MIN
    assert any("not an exact synonym" in line for line in suggestion.explanation)


def test_cross_column_overlap_suggests_manager_without_resolving_it():
    suggestions = suggest_mappings(
        employee_sheet(
            column("Staff Code", 0, distinct_ratio=1.0, null_ratio=0.0),
            column("Line Manager Code", 1, distinct_ratio=0.4, null_ratio=0.0),
            candidates=(
                RelationshipCandidate(
                    left_column="Line Manager Code",
                    right_column="Staff Code",
                    overlap_count=10,
                    left_coverage=0.95,
                    right_coverage=0.4,
                ),
            ),
        )
    )
    manager = one(suggestions, "Line Manager Code", "manager_id")

    assert manager.review_band == ReviewBand.MEDIUM
    assert any("overlap" in line.lower() for line in manager.explanation)
    assert manager.disposition == Disposition.MAP
    assert one(suggestions, "Staff Code", "employee_id").review_band == ReviewBand.HIGH


def test_date_and_currency_columns_are_not_used_as_identifiers():
    dated = suggest_mappings(
        employee_sheet(
            column("employee_id", inferred_type="date", date_formats={"%Y-%m-%d": 4})
        )
    )
    priced = suggest_mappings(
        employee_sheet(column("staff_code", inferred_type="decimal", currencies={"USD": 4}))
    )

    date_suggestion = one(dated, "employee_id", None)
    currency_suggestion = one(priced, "staff_code", None)
    assert date_suggestion.disposition == Disposition.CUSTOM
    assert currency_suggestion.disposition == Disposition.CUSTOM
    assert any("date" in line.lower() for line in date_suggestion.explanation)
    assert any("currency" in line.lower() for line in currency_suggestion.explanation)


def test_single_date_format_and_currency_become_transforms():
    dates = suggest_mappings(
        SheetProfile(
            sheet_name="Requests",
            classified_entity="hr_request",
            columns=[
                column("request_id", 0),
                column("submitted_on", 1, inferred_type="date", date_formats={"%d/%m/%Y": 6}),
            ],
        )
    )
    amounts = suggest_mappings(
        SheetProfile(
            sheet_name="Claims",
            classified_entity="expense_claim",
            columns=[
                column("claim_id", 0),
                column("amount", 1, currencies={"$": 5}, min_value="10", max_value="80"),
            ],
        )
    )

    submitted = one(dates, "submitted_on", "submitted_on")
    amount = one(amounts, "amount", "amount")
    assert submitted.transform == "date:%d/%m/%Y"
    assert amount.transform == "currency"
    assert any("10" in line and "80" in line for line in amount.explanation)


def test_unassigned_sheet_preserves_every_column():
    suggestions = suggest_mappings(
        SheetProfile(
            sheet_name="Mystery",
            classified_entity=None,
            columns=[column("Alpha", 0), column("Beta", 1)],
        )
    )

    assert [suggestion.source_field for suggestion in suggestions] == ["Alpha", "Beta"]
    assert all(suggestion.disposition == Disposition.CUSTOM for suggestion in suggestions)
    assert all(suggestion.canonical_entity is None for suggestion in suggestions)
    assert all(suggestion.review_band == ReviewBand.LOW for suggestion in suggestions)


def test_unknown_entity_does_not_invent_fields():
    suggestions = suggest_mappings(
        SheetProfile(
            sheet_name="Mystery",
            classified_entity="cost_centre",
            columns=[column("Staff Code")],
        )
    )

    suggestion = one(suggestions, "Staff Code", None)
    assert suggestion.disposition == Disposition.CUSTOM
    assert "cost_centre" in " ".join(suggestion.explanation)


def test_weak_overlap_does_not_create_a_reference():
    suggestions = suggest_mappings(
        employee_sheet(
            column("Line Manager Code"),
            candidates=(
                RelationshipCandidate(
                    left_column="Line Manager Code",
                    right_column="Staff Code",
                    overlap_count=2,
                    left_coverage=0.5,
                    right_coverage=0.1,
                ),
            ),
        )
    )

    assert one(suggestions, "Line Manager Code", None).disposition == Disposition.CUSTOM


def test_exact_synonym_with_compatible_type_stays_high():
    submitted = one(
        suggest_mappings(
            SheetProfile(
                sheet_name="Requests",
                classified_entity="hr_request",
                columns=[column("submitted_on", inferred_type="date", date_formats={"%Y-%m-%d": 4})],
            )
        ),
        "submitted_on",
        "submitted_on",
    )
    amount = one(
        suggest_mappings(
            SheetProfile(
                sheet_name="Claims",
                classified_entity="expense_claim",
                columns=[column("amount", currencies={"$": 5})],
            )
        ),
        "amount",
        "amount",
    )
    leader = one(
        suggest_mappings(employee_sheet(column("is_department_leader", inferred_type="boolean"))),
        "is_department_leader",
        "is_department_leader",
    )

    for suggestion in (submitted, amount, leader):
        assert suggestion.disposition == Disposition.MAP
        assert suggestion.review_band == ReviewBand.HIGH
        assert suggestion.confidence >= HIGH_BAND_MIN
        assert any("agree" in line for line in suggestion.explanation)
    assert submitted.transform == "date:%Y-%m-%d"
    assert amount.transform == "currency"
    assert leader.transform == "boolean"


def test_exact_synonym_with_conflicting_type_requires_review():
    bare = one(
        suggest_mappings(
            SheetProfile(
                sheet_name="Claims",
                classified_entity="expense_claim",
                columns=[column("amount")],
            )
        ),
        "amount",
        "amount",
    )
    conflicting = one(
        suggest_mappings(
            SheetProfile(
                sheet_name="Claims",
                classified_entity="expense_claim",
                columns=[column("amount", inferred_type="string")],
            )
        ),
        "amount",
        "amount",
    )

    assert bare.disposition == Disposition.MAP
    assert bare.review_band == ReviewBand.HIGH
    assert conflicting.disposition == Disposition.MAP
    assert conflicting.review_band == ReviewBand.MEDIUM
    assert conflicting.confidence < HIGH_BAND_MIN
    assert conflicting.confidence >= MEDIUM_BAND_MIN
    assert conflicting.confidence < bare.confidence
    assert conflicting.confidence <= HIGH_BAND_MIN - 0.1
    assert conflicting.transform is None
    assert any("conflict" in line and "review required" in line for line in conflicting.explanation)


def test_exact_synonym_with_strongly_contradictory_type_stays_custom():
    cases = [
        (
            "hr_request",
            column("submitted_on", currencies={"$": 4}),
        ),
        (
            "expense_claim",
            column("amount", inferred_type="date", date_formats={"%Y-%m-%d": 3}),
        ),
        (
            "employee",
            column("is_department_leader", inferred_type="date"),
        ),
    ]

    for entity, source in cases:
        suggestions = suggest_mappings(
            SheetProfile(
                sheet_name="Source",
                classified_entity=entity,
                columns=[source],
            )
        )
        suggestion = one(suggestions, source.source_name, None)
        assert suggestion.disposition == Disposition.CUSTOM
        assert suggestion.review_band == ReviewBand.LOW
        assert suggestion.confidence < MEDIUM_BAND_MIN
        assert suggestion.transform is None
        assert suggestion.canonical_entity == entity
        text = " ".join(suggestion.explanation).lower()
        assert "synonym" in text
        assert "strongly contradict" in text
        assert "custom attribute" in text
        assert source.source_name in {item.source_field for item in suggestions}


def test_exact_synonym_without_inferred_type_keeps_its_rank():
    suggestion = one(
        suggest_mappings(employee_sheet(column("Staff Code"))),
        "Staff Code",
        "employee_id",
    )

    assert suggestion.disposition == Disposition.MAP
    assert suggestion.review_band == ReviewBand.HIGH
    assert HIGH_BAND_MIN <= suggestion.confidence < 0.99
    assert any("synonym" in line.lower() for line in suggestion.explanation)
    assert not any("conflict" in line or "contradict" in line for line in suggestion.explanation)


def test_unknown_column_is_not_forced_onto_a_canonical_field():
    suggestion = one(
        suggest_mappings(employee_sheet(column("Favourite Snack", inferred_type="string"))),
        "Favourite Snack",
        None,
    )

    assert suggestion.disposition == Disposition.CUSTOM
    assert suggestion.review_band == ReviewBand.LOW
    assert suggestion.canonical_field is None
    assert suggestion.confidence < MEDIUM_BAND_MIN


def test_suggestion_band_must_match_its_rank():
    with pytest.raises(ValueError, match="review band"):
        FieldSuggestion(
            source_field="Grade",
            canonical_entity="employee",
            canonical_field="job_level",
            confidence=0.95,
            review_band=ReviewBand.LOW,
            explanation=["exact normalized synonym for job_level"],
            disposition=Disposition.MAP,
        )
