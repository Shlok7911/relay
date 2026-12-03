"""Compare a saved profile structure with a new upload.

Relationship items report a change in identifier-overlap evidence. They do not
mean a business relationship is broken, and nothing here resolves or creates one.
A missing structure means the profile only has a header fingerprint.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from relay.ingestion.pipeline import UploadAnalysis
from relay.registry.names import normalize_name


@dataclass(frozen=True)
class DriftItem:
    kind: str
    sheet_name: str | None = None
    source_field: str | None = None
    other_field: str | None = None
    previous_value: str | None = None
    current_value: str | None = None


def structure_document(
    sheets: Iterable[tuple[str, str | None, Iterable[tuple[str, str | None]]]],
    candidates: Iterable[tuple[str, str, str, str, str]],
) -> dict:
    """Build the JSON stored on a mapping profile.

    Each sheet tuple is ``(name, classified_entity, columns)``. Each column is
    ``(source_name, inferred_type)``. Each candidate is
    ``(left_sheet, left_column, right_sheet, right_column, kind)``.
    """

    return {
        "sheets": [
            {
                "name": name,
                "classified_entity": classified_entity,
                "columns": [
                    {"source_name": source_name, "inferred_type": inferred_type}
                    for source_name, inferred_type in columns
                ],
            }
            for name, classified_entity, columns in sheets
        ],
        "relationship_candidates": [
            {
                "left_sheet": left_sheet,
                "left_column": left_column,
                "right_sheet": right_sheet,
                "right_column": right_column,
                "kind": kind,
            }
            for left_sheet, left_column, right_sheet, right_column, kind in candidates
        ],
    }


def structure_from_analysis(analysis: UploadAnalysis) -> dict:
    sheets: list[tuple[str, str | None, list[tuple[str, str | None]]]] = []
    candidates: list[tuple[str, str, str, str, str]] = []
    for sheet in analysis.sheets:
        profile = sheet.assessment.profile
        sheets.append(
            (
                profile.sheet_name,
                profile.classified_entity,
                [
                    (column.source_name, column.inferred_type)
                    for column in profile.columns
                ],
            )
        )
        for candidate in profile.relationship_candidates:
            right_sheet = candidate.right_sheet or profile.sheet_name
            candidates.append(
                (
                    profile.sheet_name,
                    candidate.left_column,
                    right_sheet,
                    candidate.right_column,
                    candidate.kind,
                )
            )
    return structure_document(sheets, candidates)


def compare_structure(saved: dict | None, current: dict) -> tuple[DriftItem, ...]:
    """Classify structural differences. A null snapshot produces no items."""

    if not isinstance(saved, dict):
        return ()
    items: list[DriftItem] = []
    previous_sheets = _sheet_index(saved)
    current_sheets = _sheet_index(current)
    for key in sorted(set(previous_sheets) | set(current_sheets)):
        previous = previous_sheets.get(key)
        uploaded = current_sheets.get(key)
        if previous is None and uploaded is not None:
            items.append(DriftItem(kind="sheet_added", sheet_name=_text(uploaded.get("name"))))
            continue
        if uploaded is None and previous is not None:
            items.append(DriftItem(kind="sheet_removed", sheet_name=_text(previous.get("name"))))
            continue
        assert previous is not None and uploaded is not None
        items.extend(_sheet_drift(previous, uploaded))
    items.extend(
        _candidate_drift(
            _candidate_index(saved),
            _candidate_index(current),
        )
    )
    items.sort(
        key=lambda item: (
            item.kind,
            item.sheet_name or "",
            item.source_field or "",
            item.other_field or "",
            item.previous_value or "",
            item.current_value or "",
        )
    )
    return tuple(items)


def _sheet_drift(previous: dict, uploaded: dict) -> list[DriftItem]:
    items: list[DriftItem] = []
    sheet_name = _text(uploaded.get("name")) or _text(previous.get("name"))
    previous_entity = previous.get("classified_entity")
    uploaded_entity = uploaded.get("classified_entity")
    if previous_entity != uploaded_entity:
        items.append(
            DriftItem(
                kind="classification_changed",
                sheet_name=sheet_name,
                previous_value=_optional_text(previous_entity),
                current_value=_optional_text(uploaded_entity),
            )
        )
    previous_columns = _column_index(previous)
    uploaded_columns = _column_index(uploaded)
    removed = set(previous_columns) - set(uploaded_columns)
    added = set(uploaded_columns) - set(previous_columns)
    shared = set(previous_columns) & set(uploaded_columns)
    types_changed = [
        token
        for token in shared
        if previous_columns[token].get("inferred_type") != uploaded_columns[token].get("inferred_type")
    ]
    if len(removed) == 1 and len(added) == 1 and not types_changed:
        old = previous_columns[next(iter(removed))]
        new = uploaded_columns[next(iter(added))]
        items.append(
            DriftItem(
                kind="column_renamed",
                sheet_name=sheet_name,
                source_field=_text(old.get("source_name")),
                other_field=_text(new.get("source_name")),
            )
        )
    else:
        for token in sorted(removed):
            items.append(
                DriftItem(
                    kind="column_removed",
                    sheet_name=sheet_name,
                    source_field=_text(previous_columns[token].get("source_name")),
                )
            )
        for token in sorted(added):
            items.append(
                DriftItem(
                    kind="column_added",
                    sheet_name=sheet_name,
                    source_field=_text(uploaded_columns[token].get("source_name")),
                )
            )
    for token in sorted(types_changed):
        column = uploaded_columns[token]
        items.append(
            DriftItem(
                kind="type_changed",
                sheet_name=sheet_name,
                source_field=_text(column.get("source_name")),
                previous_value=_optional_text(previous_columns[token].get("inferred_type")),
                current_value=_optional_text(column.get("inferred_type")),
            )
        )
    return items


def _candidate_drift(previous: dict[tuple, dict], current: dict[tuple, dict]) -> list[DriftItem]:
    items: list[DriftItem] = []
    for key in sorted(set(previous) - set(current)):
        candidate = previous[key]
        items.append(_candidate_item("relationship_removed", candidate, previous=True))
    for key in sorted(set(current) - set(previous)):
        candidate = current[key]
        items.append(_candidate_item("relationship_added", candidate, previous=False))
    return items


def _candidate_item(kind: str, candidate: dict, *, previous: bool) -> DriftItem:
    right_sheet = _text(candidate.get("right_sheet"))
    return DriftItem(
        kind=kind,
        sheet_name=_text(candidate.get("left_sheet")),
        source_field=_text(candidate.get("left_column")),
        other_field=_text(candidate.get("right_column")),
        previous_value=right_sheet if previous else None,
        current_value=None if previous else right_sheet,
    )


def _sheet_index(structure: dict) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for sheet in structure.get("sheets") or []:
        if isinstance(sheet, dict) and sheet.get("name"):
            index[str(sheet["name"]).casefold()] = sheet
    return index


def _column_index(sheet: dict) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for column in sheet.get("columns") or []:
        if not isinstance(column, dict):
            continue
        source_name = column.get("source_name")
        if not source_name:
            continue
        token = normalize_name(str(source_name)) or str(source_name).casefold()
        index.setdefault(token, column)
    return index


def _candidate_index(structure: dict) -> dict[tuple, dict]:
    index: dict[tuple, dict] = {}
    for candidate in structure.get("relationship_candidates") or []:
        if not isinstance(candidate, dict):
            continue
        key = (
            str(candidate.get("left_sheet") or "").casefold(),
            _token(candidate.get("left_column")),
            str(candidate.get("right_sheet") or "").casefold(),
            _token(candidate.get("right_column")),
            str(candidate.get("kind") or ""),
        )
        index.setdefault(key, candidate)
    return index


def _token(value: object) -> str:
    text = "" if value is None else str(value)
    return normalize_name(text) or text.casefold()


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text or None


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    return str(value)
