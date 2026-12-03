"""Build API payloads from an analysis or from stored metadata."""

from pathlib import Path

from openpyxl import load_workbook

from relay.ingestion.drift import DriftItem
from relay.ingestion.uploads import AcceptedUpload, SavedMappingRecord
from relay.models import ColumnProfile as ColumnProfileRow
from relay.models import ColumnRelationshipCandidate, DatasetSheet
from relay.schemas.dataset import SheetAssessment
from relay.schemas.http import (
    CandidateView,
    ColumnProfileView,
    DiscoveredSheetView,
    DriftItemView,
    ImportCreated,
    SavedMappingView,
    SheetSuggestionsView,
    SheetView,
    SuggestionView,
)
from relay.schemas.mapping import ColumnProfile, FieldSuggestion, RelationshipCandidate


def import_created(upload: AcceptedUpload) -> ImportCreated:
    return ImportCreated(
        job_id=upload.job_id,
        status=upload.status,
        filename=upload.filename,
        sha256=upload.sha256,
        size=upload.size,
        media_type=upload.media_type,
        structural_fingerprint=upload.structural_fingerprint,
        mapping_profile_id=upload.mapping_profile_id,
        fingerprint_matches=upload.fingerprint_matches,
        sheets=[_discovered(sheet.assessment) for sheet in upload.analysis.sheets],
        suggestions=[
            _suggestions(sheet.assessment.profile.sheet_name, sheet.suggestions)
            for sheet in upload.analysis.sheets
        ],
        saved_mappings=[_saved(mapping) for mapping in upload.saved_mappings],
        drift=[_drift(item) for item in upload.drift],
    )


def stored_sheets(sheets: list[DatasetSheet], storage_path: Path | None) -> list[SheetView]:
    order = _workbook_order(storage_path)
    position = {name: index for index, name in enumerate(order or [])}

    def sort_key(sheet: DatasetSheet) -> tuple[int, str]:
        return (position.get(sheet.name, len(position)), sheet.name.casefold())

    views: list[SheetView] = []
    for sheet in sorted(sheets, key=sort_key):
        columns = sorted(sheet.column_profiles, key=lambda column: column.ordinal)
        candidates = sorted(
            sheet.outgoing_candidates,
            key=lambda candidate: (candidate.left_column, candidate.right_column),
        )
        views.append(
            SheetView(
                name=sheet.name,
                header_row=sheet.header_row,
                row_count=sheet.row_count,
                column_count=sheet.column_count,
                classified_entity=sheet.classified_entity,
                classification_rank=sheet.classification_rank,
                columns=[_stored_column(column) for column in columns],
                relationship_candidates=[_stored_candidate(candidate) for candidate in candidates],
            )
        )
    return views


def _discovered(assessment: SheetAssessment) -> DiscoveredSheetView:
    profile = assessment.profile
    columns = tuple(profile.columns)
    return DiscoveredSheetView(
        name=profile.sheet_name,
        header_row=assessment.header_row,
        row_count=profile.row_count or 0,
        column_count=len(columns),
        classified_entity=profile.classified_entity,
        classification_rank=assessment.classification_rank,
        explanation=list(assessment.explanation),
        columns=[_profile_column(column) for column in columns],
        relationship_candidates=[_profile_candidate(candidate) for candidate in profile.relationship_candidates],
    )


def _suggestions(sheet_name: str, suggestions: tuple[FieldSuggestion, ...]) -> SheetSuggestionsView:
    return SheetSuggestionsView(
        sheet_name=sheet_name,
        suggestions=[
            SuggestionView(
                source_field=suggestion.source_field,
                canonical_entity=suggestion.canonical_entity,
                canonical_field=suggestion.canonical_field,
                confidence=suggestion.confidence,
                review_band=suggestion.review_band.value,
                explanation=list(suggestion.explanation),
                transform=suggestion.transform,
                disposition=suggestion.disposition.value,
            )
            for suggestion in suggestions
        ],
    )


def saved_mapping_view(mapping: SavedMappingRecord) -> SavedMappingView:
    return _saved(mapping)


def _drift(item: DriftItem) -> DriftItemView:
    return DriftItemView(
        kind=item.kind,
        sheet_name=item.sheet_name,
        source_field=item.source_field,
        other_field=item.other_field,
        previous_value=item.previous_value,
        current_value=item.current_value,
    )


def _saved(mapping: SavedMappingRecord) -> SavedMappingView:
    return SavedMappingView(
        sheet_name=mapping.sheet_name,
        source_field=mapping.source_field,
        canonical_entity=mapping.canonical_entity,
        canonical_field=mapping.canonical_field,
        disposition=mapping.disposition,
        transform=mapping.transform,
        rank_score=mapping.rank_score,
        explanation=list(mapping.explanation),
        origin=mapping.origin,
    )


def _profile_column(column: ColumnProfile) -> ColumnProfileView:
    return ColumnProfileView(
        source_name=column.source_name,
        ordinal=column.ordinal,
        inferred_type=column.inferred_type,
        null_count=column.null_count or 0,
        null_ratio=column.null_ratio or 0.0,
        distinct_count=column.distinct_count or 0,
        distinct_ratio=column.distinct_ratio or 0.0,
        min_value=column.min_value,
        max_value=column.max_value,
        date_formats=dict(column.date_formats),
        currencies=dict(column.currencies),
        sample_values=list(column.sample_values),
        pattern_tags=list(column.pattern_tags),
    )


def _profile_candidate(candidate: RelationshipCandidate) -> CandidateView:
    return CandidateView(
        left_column=candidate.left_column,
        right_column=candidate.right_column,
        right_sheet=candidate.right_sheet or "",
        overlap_count=candidate.overlap_count,
        left_coverage=candidate.left_coverage,
        right_coverage=candidate.right_coverage,
        kind=candidate.kind,
    )


def _stored_column(column: ColumnProfileRow) -> ColumnProfileView:
    return ColumnProfileView(
        source_name=column.source_name,
        ordinal=column.ordinal,
        inferred_type=column.inferred_type,
        null_count=column.null_count,
        null_ratio=column.null_ratio,
        distinct_count=column.distinct_count,
        distinct_ratio=column.distinct_ratio,
        min_value=column.min_value,
        max_value=column.max_value,
        date_formats={str(key): int(value) for key, value in dict(column.date_formats or {}).items()},
        currencies={str(key): int(value) for key, value in dict(column.currencies or {}).items()},
        sample_values=[str(value) for value in list(column.sample_values or [])],
        pattern_tags=[str(value) for value in list(column.pattern_tags or [])],
    )


def _stored_candidate(candidate: ColumnRelationshipCandidate) -> CandidateView:
    right_name = candidate.right_sheet.name if candidate.right_sheet is not None else ""
    return CandidateView(
        left_column=candidate.left_column,
        right_column=candidate.right_column,
        right_sheet=right_name,
        overlap_count=candidate.overlap_count,
        left_coverage=candidate.left_coverage,
        right_coverage=candidate.right_coverage,
        kind=candidate.kind.value if hasattr(candidate.kind, "value") else str(candidate.kind),
    )


def _workbook_order(path: Path | None) -> list[str] | None:
    if path is None or path.suffix.lower() != ".xlsx" or not path.is_file():
        return None
    workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        return list(workbook.sheetnames)
    finally:
        workbook.close()
