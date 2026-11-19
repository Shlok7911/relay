from relay.ingestion.discover import discover_table
from relay.ingestion.profile import profile_sheets
from relay.schemas.dataset import DiscoveredSheet, RawTable
from relay.schemas.mapping import SheetProfile


def _sheet(name: str, headers: list[str], rows: list[list[str]]) -> DiscoveredSheet:
    return DiscoveredSheet(
        name=name,
        header_row=0,
        headers=tuple(headers),
        rows=tuple(tuple(row) for row in rows),
    )


def _only(profile: SheetProfile, header: str):
    matches = [column for column in profile.columns if column.source_name == header]
    assert len(matches) == 1
    return matches[0]


def test_profile_counts_distinct_values_and_numeric_bounds():
    profile = profile_sheets([_sheet("Numbers", ["Amount"], [["10"], ["2"], ["100"], [""]])])[0]
    amount = _only(profile, "Amount")

    assert profile.row_count == 4
    assert amount.distinct_count == 3
    assert amount.null_count == 1
    assert amount.null_ratio == 0.25
    assert amount.distinct_ratio == 1
    assert amount.inferred_type == "decimal"
    assert amount.min_value == "2"
    assert amount.max_value == "100"
    assert amount.sample_values == ["10", "2", "100"]


def test_mixed_date_formats_stay_in_the_histogram():
    profile = profile_sheets(
        [_sheet("Dates", ["Submitted"], [["2020-05-01"], ["13/01/2026"], ["13 January 2026"]])]
    )[0]
    submitted = _only(profile, "Submitted")

    assert submitted.inferred_type == "date"
    assert set(submitted.date_formats) == {"%Y-%m-%d", "%d/%m/%Y", "%d %B %Y"}
    assert submitted.min_value == "2020-05-01"
    assert submitted.max_value == "2026-01-13"


def test_ambiguous_slash_dates_are_not_collapsed_to_one_format():
    profile = profile_sheets([_sheet("Dates", ["Submitted"], [["01/02/2026"], ["03/04/2026"]])])[0]
    submitted = _only(profile, "Submitted")

    assert submitted.date_formats == {"%d/%m/%Y": 2, "%m/%d/%Y": 2}
    assert submitted.min_value == "01/02/2026"
    assert submitted.max_value == "03/04/2026"


def test_currency_symbols_tag_a_majority_column_and_ignore_a_minority():
    tagged = profile_sheets([_sheet("Money", ["Amount"], [["$10"], ["$20"], ["£5"]])])[0]
    mixed = profile_sheets(
        [_sheet("Money", ["Amount"], [["$10"], ["rent"], ["deposit"], ["fee"]])]
    )[0]
    amount = _only(tagged, "Amount")
    stray = _only(mixed, "Amount")

    assert amount.inferred_type == "currency"
    assert amount.currencies == {"$": 2, "£": 1}
    assert "currency" in amount.pattern_tags
    assert amount.min_value == "5"
    assert amount.max_value == "20"
    assert stray.inferred_type == "string"
    assert stray.currencies == {}
    assert "currency" not in stray.pattern_tags


def test_reporting_column_covered_by_staff_code_is_a_candidate():
    profile = profile_sheets(
        [
            _sheet(
                "People",
                ["Staff Code", "Reporting To"],
                [
                    ["E1", "E1"],
                    ["E2", "E1"],
                    ["E3", "E2"],
                    ["E4", "E3"],
                ],
            )
        ]
    )[0]

    assert len(profile.relationship_candidates) == 1
    candidate = profile.relationship_candidates[0]
    assert candidate.left_column == "Reporting To"
    assert candidate.right_column == "Staff Code"
    assert candidate.right_sheet == "People"
    assert candidate.kind == "identifier_reference"
    assert candidate.overlap_count == 3
    assert candidate.left_coverage == 1
    assert "identifier" in _only(profile, "Staff Code").pattern_tags


def test_low_coverage_or_small_overlap_emits_no_candidate():
    low_coverage = profile_sheets(
        [
            _sheet(
                "People",
                ["Staff Code", "Reporting To"],
                [
                    ["E1", "E1"],
                    ["E2", "E1"],
                    ["E3", "E2"],
                    ["E4", "E3"],
                    ["E5", "Z9"],
                    ["E6", "Z9"],
                    ["E7", "Z8"],
                    ["E8", "Z8"],
                ],
            )
        ]
    )[0]
    small_overlap = profile_sheets(
        [
            _sheet(
                "People",
                ["Staff Code", "Reporting To"],
                [["E1", "E1"], ["E2", "E1"], ["E3", "E2"], ["E4", "E2"]],
            )
        ]
    )[0]

    assert low_coverage.relationship_candidates == ()
    assert small_overlap.relationship_candidates == ()


def test_cross_sheet_candidate_points_at_the_identifier_sheet():
    profiles = profile_sheets(
        [
            _sheet("People", ["Staff Code"], [["E1"], ["E2"], ["E3"], ["E4"]]),
            _sheet(
                "Requests",
                ["Employee"],
                [["E1"], ["E1"], ["E2"], ["E3"]],
            ),
        ]
    )
    requests = next(profile for profile in profiles if profile.sheet_name == "Requests")

    assert len(requests.relationship_candidates) == 1
    candidate = requests.relationship_candidates[0]
    assert candidate.left_column == "Employee"
    assert candidate.right_column == "Staff Code"
    assert candidate.right_sheet == "People"
    assert candidate.overlap_count == 3
    assert candidate.left_coverage == 1


def test_a_minority_of_dates_does_not_mark_the_column_as_a_date():
    profile = profile_sheets(
        [_sheet("Notes", ["Comment"], [["2020-05-01"], ["hello"], ["world"], ["there"]])]
    )[0]
    comment = _only(profile, "Comment")

    assert comment.inferred_type == "string"
    assert comment.date_formats == {}


def test_title_banner_is_not_the_header_row():
    discovered = discover_table(
        RawTable(
            name="People",
            rows=(
                ("People export",),
                (),
                ("Staff Code", "Org Unit"),
                ("E1", "Finance"),
            ),
        )
    )

    assert discovered is not None
    assert discovered.header_row == 2
    assert discovered.headers == ("Staff Code", "Org Unit")
    assert discovered.rows == (("E1", "Finance"),)
