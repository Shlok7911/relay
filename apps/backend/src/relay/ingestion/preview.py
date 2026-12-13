"""Assemble a reproducible import preview.

This module reads confirmed mappings, source cells, and an existing
relationship snapshot. It does not resolve references again and it does not
write operational rows.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from relay.ingestion.transforms import TransformFailure, render_value, transform_value
from relay.registry.types import CanonicalEntity, CanonicalField, FieldType, Registry
from relay.schemas.relationships import ResolvedIssue, ResolvedLink, SourceSheet

_FORMULA_NOTE = " The cell was a formula and was not evaluated."


@dataclass(frozen=True)
class MappedColumn:
    """One confirmed source column, including the stored transform hint."""

    sheet_name: str
    source_field: str
    canonical_entity: str | None
    canonical_field: str | None
    disposition: str
    transform_spec: str | None = None


@dataclass(frozen=True)
class PreviewField:
    kind: str
    name: str
    source_field: str
    raw: str
    value: object | None


@dataclass(frozen=True)
class PreviewIssue:
    severity: str
    code: str
    message: str
    sheet_name: str | None = None
    source_row: int | None = None
    field_name: str | None = None


@dataclass(frozen=True)
class PreviewRow:
    sheet_name: str
    source_row: int
    entity_type: str
    source_identifier: str | None
    proposed_action: str
    row_outcome: str
    fields: tuple[PreviewField, ...]


@dataclass(frozen=True)
class PreviewPlan:
    rows: tuple[PreviewRow, ...]
    issues: tuple[PreviewIssue, ...]
    skipped_sheets: tuple[str, ...]
    insert_count: int
    reject_count: int
    update_count: int
    unchanged_count: int
    blocking_count: int
    warning_count: int
    content_hash: str
    entity_insert_counts: tuple[tuple[str, int], ...]

    @property
    def ready_to_commit(self) -> bool:
        return self.blocking_count == 0 and self.reject_count == 0

    @property
    def records_to_insert(self) -> tuple[PreviewRow, ...]:
        if not self.ready_to_commit:
            return ()
        return tuple(row for row in self.rows if row.proposed_action == "insert")


@dataclass
class _Draft:
    sheet_name: str
    source_row: int
    entity: str
    source_identifier: str | None
    fields: list[PreviewField]
    issues: list[PreviewIssue]
    parents: list[tuple[str, int, str, str | None]]


def build_preview(
    sheets: Sequence[SourceSheet],
    mappings: Sequence[MappedColumn],
    links: Sequence[ResolvedLink],
    relationship_issues: Sequence[ResolvedIssue],
    registry: Registry,
    existing_identifiers: Mapping[str, set[str]] | None = None,
    *,
    entity_cycles: Sequence[Sequence[str]] = (),
    blocked_entities: Sequence[str] = (),
    omitted_optional_fields: frozenset[tuple[str, str]] = frozenset(),
) -> PreviewPlan:
    """Project source rows into canonical records for the current snapshot."""

    present = existing_identifiers or {}
    link_index = {
        (link.sheet_name, link.source_row, link.canonical_field): link for link in links
    }
    relationship_errors = _issues_by_row(relationship_issues, "error")
    relationship_warnings = _issues_by_row(relationship_issues, "warning")
    sheet_issues: list[PreviewIssue] = []
    sheet_issues.extend(_dependency_issues(entity_cycles, blocked_entities))
    drafts: list[_Draft] = []
    skipped: list[str] = []
    for sheet in sheets:
        sheet_mappings = tuple(item for item in mappings if item.sheet_name == sheet.name)
        mapped = tuple(
            item
            for item in sheet_mappings
            if item.disposition == "map"
            and item.canonical_field
            and item.canonical_entity == sheet.classified_entity
        )
        if sheet.classified_entity is None or not mapped:
            skipped.append(sheet.name)
            sheet_issues.append(
                PreviewIssue(
                    severity="warning",
                    code="sheet_skipped",
                    message=(
                        f"Sheet {sheet.name} is not imported as an operational entity."
                    ),
                    sheet_name=sheet.name,
                )
            )
            continue
        entity = registry.entity_for(sheet.classified_entity)
        mapped_names = {item.canonical_field for item in mapped}
        for field in entity.fields:
            if field.required and field.name not in mapped_names:
                sheet_issues.append(
                    PreviewIssue(
                        severity="error",
                        code="unmapped_required_field",
                        message=(
                            f"Required field {field.name} is not mapped on sheet {sheet.name}."
                        ),
                        sheet_name=sheet.name,
                        field_name=field.name,
                    )
                )
        custom = tuple(item for item in sheet_mappings if item.disposition == "custom")
        drafts.extend(
            _draft_rows(
                sheet,
                entity,
                mapped,
                custom,
                link_index,
                present.get(entity.key, set()),
                omitted_optional_fields,
            )
        )
    _propagate_parents(drafts, relationship_errors)
    rows = tuple(
        _finish_row(draft, relationship_errors, relationship_warnings) for draft in drafts
    )
    rows = tuple(sorted(rows, key=lambda row: (row.sheet_name, row.source_row)))
    ingestion = tuple(
        sorted(
            [*sheet_issues, *(issue for draft in drafts for issue in draft.issues)],
            key=_issue_key,
        )
    )
    skipped_sheets = tuple(sorted(skipped))
    blocking = sum(1 for issue in relationship_issues if issue.severity == "error")
    blocking += sum(1 for issue in ingestion if issue.severity == "error")
    warnings = sum(1 for issue in relationship_issues if issue.severity == "warning")
    warnings += sum(1 for issue in ingestion if issue.severity == "warning")
    insert_count = sum(1 for row in rows if row.proposed_action == "insert")
    reject_count = sum(1 for row in rows if row.proposed_action == "reject")
    counts: dict[str, int] = {}
    for row in rows:
        if row.proposed_action == "insert":
            counts[row.entity_type] = counts.get(row.entity_type, 0) + 1
    plan = PreviewPlan(
        rows=rows,
        issues=ingestion,
        skipped_sheets=skipped_sheets,
        insert_count=insert_count,
        reject_count=reject_count,
        update_count=0,
        unchanged_count=0,
        blocking_count=blocking,
        warning_count=warnings,
        content_hash="",
        entity_insert_counts=tuple(sorted(counts.items())),
    )
    return PreviewPlan(
        rows=plan.rows,
        issues=plan.issues,
        skipped_sheets=plan.skipped_sheets,
        insert_count=plan.insert_count,
        reject_count=plan.reject_count,
        update_count=0,
        unchanged_count=0,
        blocking_count=plan.blocking_count,
        warning_count=plan.warning_count,
        content_hash=_content_hash(plan),
        entity_insert_counts=plan.entity_insert_counts,
    )


def _draft_rows(
    sheet: SourceSheet,
    entity: CanonicalEntity,
    mapped: tuple[MappedColumn, ...],
    custom: tuple[MappedColumn, ...],
    links: dict[tuple[str, int, str], ResolvedLink],
    existing: set[str],
    omitted_optional_fields: frozenset[tuple[str, str]] = frozenset(),
) -> list[_Draft]:
    by_name = {field.name: field for field in entity.fields}
    ordinals = {name: index for index, name in enumerate(sheet.headers)}
    primary = entity.primary_field().name
    drafts: list[_Draft] = []
    for position, cells in enumerate(sheet.rows):
        source_row = sheet.source_rows[position]
        fields: list[PreviewField] = []
        issues: list[PreviewIssue] = []
        parents: list[tuple[str, int, str, str | None]] = []
        values: dict[str, object | None] = {}
        for column in mapped:
            field = by_name.get(column.canonical_field or "")
            if field is None:
                continue
            ordinal = ordinals.get(column.source_field)
            raw = cells[ordinal] if ordinal is not None and ordinal < len(cells) else ""
            formula = ordinal is not None and (source_row, ordinal) in sheet.formula_cells
            if field.data_type == FieldType.REF:
                value, ref_issues, parent = _reference(
                    sheet.name,
                    source_row,
                    field,
                    raw,
                    formula,
                    links.get((sheet.name, source_row, field.name)),
                    omitted=(entity.key, field.name) in omitted_optional_fields,
                )
                issues.extend(ref_issues)
                if parent is not None:
                    parents.append(parent)
            else:
                value, failure = _coerce(raw, field, column.transform_spec)
                if failure is not None:
                    issues.append(
                        _cell_issue(sheet.name, source_row, field.name, failure, formula)
                    )
                    value = None
                elif value is None and field.required:
                    issues.append(
                        _cell_issue(
                            sheet.name,
                            source_row,
                            field.name,
                            TransformFailure(
                                "missing_required_value",
                                f"Required field {field.name} is blank.",
                            ),
                            formula,
                        )
                    )
            values[field.name] = value
            fields.append(
                PreviewField(
                    kind="canonical",
                    name=field.name,
                    source_field=column.source_field,
                    raw=raw,
                    value=render_value(value),
                )
            )
        for column in custom:
            ordinal = ordinals.get(column.source_field)
            raw = cells[ordinal] if ordinal is not None and ordinal < len(cells) else ""
            text = raw.strip()
            if text == "":
                continue
            fields.append(
                PreviewField(
                    kind="custom",
                    name=column.source_field,
                    source_field=column.source_field,
                    raw=raw,
                    value=text,
                )
            )
        identifier = values.get(primary)
        source_identifier = identifier if isinstance(identifier, str) and identifier else None
        if (
            source_identifier is not None
            and source_identifier in existing
            and primary in values
        ):
            issues.append(
                PreviewIssue(
                    severity="error",
                    code="identifier_already_exists",
                    message=(
                        f"{entity.key} {source_identifier} already exists in this workspace."
                    ),
                    sheet_name=sheet.name,
                    source_row=source_row,
                    field_name=primary,
                )
            )
        drafts.append(
            _Draft(
                sheet_name=sheet.name,
                source_row=source_row,
                entity=entity.key,
                source_identifier=source_identifier,
                fields=fields,
                issues=issues,
                parents=parents,
            )
        )
    return drafts


def _reference(
    sheet_name: str,
    source_row: int,
    field: CanonicalField,
    raw: str,
    formula: bool,
    link: ResolvedLink | None,
    *,
    omitted: bool = False,
) -> tuple[str | None, list[PreviewIssue], tuple[str, int, str, str | None] | None]:
    if link is None and omitted and not field.required:
        message = f"{field.name} is omitted from this import."
        if formula:
            message = f"{message}{_FORMULA_NOTE}"
        return (
            None,
            [
                PreviewIssue(
                    severity="warning",
                    code="relationship_omitted",
                    message=message,
                    sheet_name=sheet_name,
                    source_row=source_row,
                    field_name=field.name,
                )
            ],
            None,
        )
    if link is None:
        return (
            None,
            [
                _cell_issue(
                    sheet_name,
                    source_row,
                    field.name,
                    TransformFailure(
                        "resolution_link_missing",
                        f"No relationship link was stored for {field.name}.",
                    ),
                    formula,
                )
            ],
            None,
        )
    if link.status == "resolved" and link.target_sheet is not None and link.target_source_row is not None:
        return (
            link.target_source_identifier,
            [],
            (link.target_sheet, link.target_source_row, link.target_entity, link.target_source_identifier),
        )
    return None, [], None


def _coerce(
    raw: str,
    field: CanonicalField,
    transform_spec: str | None,
) -> tuple[object | None, TransformFailure | None]:
    try:
        return transform_value(raw, field, transform_spec), None
    except TransformFailure as exc:
        return None, exc


def _propagate_parents(
    drafts: list[_Draft],
    relationship_errors: dict[tuple[str, int], list[ResolvedIssue]],
) -> None:
    rejected = {
        (draft.sheet_name, draft.source_row)
        for draft in drafts
        if any(issue.severity == "error" for issue in draft.issues)
        or relationship_errors.get((draft.sheet_name, draft.source_row))
    }
    changed = True
    while changed:
        changed = False
        for draft in drafts:
            key = (draft.sheet_name, draft.source_row)
            if key in rejected:
                continue
            parent = next(
                (
                    item
                    for item in draft.parents
                    if (item[0], item[1]) in rejected
                ),
                None,
            )
            if parent is None:
                continue
            target = parent[3] or parent[2]
            draft.issues.append(
                PreviewIssue(
                    severity="error",
                    code="parent_rejected",
                    message=(
                        f"This row depends on {parent[2]} {target}, which is not being imported."
                    ),
                    sheet_name=draft.sheet_name,
                    source_row=draft.source_row,
                    field_name=None,
                )
            )
            rejected.add(key)
            changed = True


def _finish_row(
    draft: _Draft,
    relationship_errors: dict[tuple[str, int], list[ResolvedIssue]],
    relationship_warnings: dict[tuple[str, int], list[ResolvedIssue]],
) -> PreviewRow:
    key = (draft.sheet_name, draft.source_row)
    errors = any(issue.severity == "error" for issue in draft.issues) or bool(relationship_errors.get(key))
    warnings = any(issue.severity == "warning" for issue in draft.issues) or bool(relationship_warnings.get(key))
    if errors:
        action, outcome = "reject", "error"
    elif warnings:
        action, outcome = "insert", "warning"
    else:
        action, outcome = "insert", "valid"
    fields = tuple(sorted(draft.fields, key=lambda item: (item.kind, item.name)))
    return PreviewRow(
        sheet_name=draft.sheet_name,
        source_row=draft.source_row,
        entity_type=draft.entity,
        source_identifier=draft.source_identifier,
        proposed_action=action,
        row_outcome=outcome,
        fields=fields,
    )


def _dependency_issues(
    entity_cycles: Sequence[Sequence[str]],
    blocked_entities: Sequence[str],
) -> list[PreviewIssue]:
    if not entity_cycles and not blocked_entities:
        return []
    cycles = ", ".join(" -> ".join(cycle) for cycle in entity_cycles) or "none"
    blocked = ", ".join(blocked_entities) or "none"
    return [
        PreviewIssue(
            severity="error",
            code="entity_dependency_unresolvable",
            message=(
                "Entity dependencies cannot be imported. "
                f"Cycles: {cycles}. Blocked entities: {blocked}."
            ),
        )
    ]


def _issues_by_row(
    issues: Sequence[ResolvedIssue],
    severity: str,
) -> dict[tuple[str, int], list[ResolvedIssue]]:
    grouped: dict[tuple[str, int], list[ResolvedIssue]] = {}
    for issue in issues:
        if issue.severity != severity or issue.sheet_name is None or issue.source_row is None:
            continue
        grouped.setdefault((issue.sheet_name, issue.source_row), []).append(issue)
    return grouped


def _cell_issue(
    sheet_name: str,
    source_row: int,
    field_name: str,
    failure: TransformFailure,
    formula: bool,
) -> PreviewIssue:
    message = failure.message
    if formula:
        message = f"{message}{_FORMULA_NOTE}"
    return PreviewIssue(
        severity="error",
        code=failure.code,
        message=message,
        sheet_name=sheet_name,
        source_row=source_row,
        field_name=field_name,
    )


def _issue_key(issue: PreviewIssue) -> tuple[str, str, int, str, str]:
    return (
        issue.sheet_name or "",
        issue.field_name or "",
        issue.source_row if issue.source_row is not None else -1,
        issue.code,
        issue.message,
    )


def _content_hash(plan: PreviewPlan) -> str:
    document = {
        "skipped_sheets": list(plan.skipped_sheets),
        "rows": [
            {
                "sheet_name": row.sheet_name,
                "source_row": row.source_row,
                "entity": row.entity_type,
                "action": row.proposed_action,
                "outcome": row.row_outcome,
                "fields": [
                    {
                        "kind": field.kind,
                        "name": field.name,
                        "source_field": field.source_field,
                        "raw": field.raw,
                        "value": field.value,
                    }
                    for field in sorted(row.fields, key=lambda item: (item.kind, item.name))
                ],
            }
            for row in sorted(plan.rows, key=lambda item: (item.sheet_name, item.source_row))
        ],
    }
    payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
