"""Store a structured dataset for one workspace.

The original file is kept on disk. Cell text is stored unchanged. This module
does not read or write knowledge documents or legacy import jobs.
"""

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import delete, insert, select, update
from sqlalchemy.orm import Session

from relay.core.logging import get_logger
from relay.ingestion.storage import configured_temp_root
from relay.models.enums import IssueSeverity, SemanticOrigin, StructuredDatasetStatus
from relay.models.structured import (
    StructuredColumn,
    StructuredColumnCorrection,
    StructuredDataset,
    StructuredDatasetVersion,
    StructuredIssue,
    StructuredRecord,
    StructuredTable,
)
from relay.structured.errors import StructuredError
from relay.structured.files import (
    content_type_for,
    inspect_filename,
    remove_dataset_files,
    storage_key_for,
    store_dataset_bytes,
)
from relay.structured.parse import parse_upload
from relay.structured.profile import ColumnProfile, IssueDraft, SheetProfile, profile_sheet
from relay.structured.semantics import (
    ROLE_BY_NAME,
    SemanticAssignment,
    assign_role,
    domain_label,
    entity_domain,
    role_label,
)
from relay.structured.validate import DATA_ISSUE_CODES, collect_reference_keys, validate_sheet

logger = get_logger(__name__)
_INSERT_BATCH = 1000


def upload_dataset(
    session: Session,
    workspace_id: UUID,
    filename: str,
    data: bytes,
    *,
    max_bytes: int,
    temp_root: Path | None = None,
) -> tuple[StructuredDataset, StructuredDatasetVersion]:
    suffix = _accept(filename, data, max_bytes)
    dataset = StructuredDataset(workspace_id=workspace_id, name=_display_name(filename))
    session.add(dataset)
    session.flush()
    version = _add_version(
        session,
        dataset,
        filename=Path(filename).name,
        suffix=suffix,
        data=data,
        version_number=1,
        previous_version_id=None,
    )
    _fill_version(session, version, suffix, data, temp_root)
    return dataset, version


def upload_version(
    session: Session,
    workspace_id: UUID,
    dataset_id: UUID,
    filename: str,
    data: bytes,
    *,
    max_bytes: int,
    temp_root: Path | None = None,
) -> tuple[StructuredDataset, StructuredDatasetVersion]:
    suffix = _accept(filename, data, max_bytes)
    dataset = _dataset(session, workspace_id, dataset_id)
    current = _current_version(session, workspace_id, dataset.id)
    next_number = 1 if current is None else current.version_number + 1
    previous_version_id = None if current is None else current.id
    if current is not None:
        current.is_current = False
        session.flush()
    version = _add_version(
        session,
        dataset,
        filename=Path(filename).name,
        suffix=suffix,
        data=data,
        version_number=next_number,
        previous_version_id=None if current is None else current.id,
    )
    dataset.updated_at = datetime.now(timezone.utc)
    _fill_version(session, version, suffix, data, temp_root)
    if previous_version_id is not None:
        from relay.structured.relationships.store import mark_version_relationships_stale

        mark_version_relationships_stale(session, workspace_id, previous_version_id)
    return dataset, version


def list_datasets(session: Session, workspace_id: UUID) -> list[tuple[StructuredDataset, StructuredDatasetVersion]]:
    rows = session.execute(
        select(StructuredDataset, StructuredDatasetVersion)
        .join(
            StructuredDatasetVersion,
            (StructuredDatasetVersion.dataset_id == StructuredDataset.id)
            & (StructuredDatasetVersion.workspace_id == StructuredDataset.workspace_id)
            & (StructuredDatasetVersion.is_current.is_(True)),
        )
        .where(StructuredDataset.workspace_id == workspace_id)
        .order_by(StructuredDataset.updated_at.desc(), StructuredDataset.id.desc())
    ).all()
    return [(dataset, version) for dataset, version in rows]


def get_dataset(session: Session, workspace_id: UUID, dataset_id: UUID) -> StructuredDataset:
    return _dataset(session, workspace_id, dataset_id)


def list_versions(session: Session, workspace_id: UUID, dataset_id: UUID) -> list[StructuredDatasetVersion]:
    _dataset(session, workspace_id, dataset_id)
    return list(
        session.scalars(
            select(StructuredDatasetVersion)
            .where(
                StructuredDatasetVersion.dataset_id == dataset_id,
                StructuredDatasetVersion.workspace_id == workspace_id,
            )
            .order_by(StructuredDatasetVersion.version_number.desc())
        ).all()
    )


def resolve_version(
    session: Session,
    workspace_id: UUID,
    dataset_id: UUID,
    version_id: UUID | None,
) -> StructuredDatasetVersion:
    _dataset(session, workspace_id, dataset_id)
    if version_id is None:
        version = _current_version(session, workspace_id, dataset_id)
        if version is None:
            raise StructuredError("version_not_found", "Dataset version does not exist.", status_code=404)
        return version
    version = session.scalar(
        select(StructuredDatasetVersion).where(
            StructuredDatasetVersion.id == version_id,
            StructuredDatasetVersion.dataset_id == dataset_id,
            StructuredDatasetVersion.workspace_id == workspace_id,
        )
    )
    if version is None:
        raise StructuredError("version_not_found", "Dataset version does not exist.", status_code=404)
    return version


def list_tables(session: Session, workspace_id: UUID, version: StructuredDatasetVersion) -> list[StructuredTable]:
    return list(
        session.scalars(
            select(StructuredTable)
            .where(
                StructuredTable.version_id == version.id,
                StructuredTable.workspace_id == workspace_id,
            )
            .order_by(StructuredTable.position.asc())
        ).all()
    )


def list_columns(session: Session, workspace_id: UUID, table: StructuredTable) -> list[StructuredColumn]:
    return list(
        session.scalars(
            select(StructuredColumn)
            .where(
                StructuredColumn.table_id == table.id,
                StructuredColumn.workspace_id == workspace_id,
            )
            .order_by(StructuredColumn.ordinal.asc())
        ).all()
    )


def list_issues(session: Session, workspace_id: UUID, version: StructuredDatasetVersion) -> list[StructuredIssue]:
    return list(
        session.scalars(
            select(StructuredIssue)
            .where(
                StructuredIssue.version_id == version.id,
                StructuredIssue.workspace_id == workspace_id,
            )
            .order_by(StructuredIssue.severity.asc(), StructuredIssue.code.asc(), StructuredIssue.row_index.asc())
        ).all()
    )


def preview_records(
    session: Session,
    workspace_id: UUID,
    version: StructuredDatasetVersion,
    table_id: UUID | None,
    *,
    limit: int,
    offset: int,
) -> tuple[StructuredTable, list[StructuredColumn], list[StructuredRecord]]:
    tables = list_tables(session, workspace_id, version)
    table = _select_table(tables, table_id)
    columns = list_columns(session, workspace_id, table)
    records = list(
        session.scalars(
            select(StructuredRecord)
            .where(
                StructuredRecord.table_id == table.id,
                StructuredRecord.workspace_id == workspace_id,
            )
            .order_by(StructuredRecord.row_index.asc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return table, columns, records


def correct_column(
    session: Session,
    workspace_id: UUID,
    dataset_id: UUID,
    column_id: UUID,
    semantic_role: str | None,
    *,
    reason: str = "Column meaning corrected by a workspace user.",
    provenance: str = "user_correction",
) -> tuple[StructuredColumn, StructuredDatasetVersion]:
    if semantic_role is not None and semantic_role not in ROLE_BY_NAME:
        raise StructuredError("unknown_role", "That column meaning is not recognised.", status_code=400)
    column = session.scalar(
        select(StructuredColumn).where(
            StructuredColumn.id == column_id,
            StructuredColumn.workspace_id == workspace_id,
        )
    )
    if column is None:
        raise StructuredError("column_not_found", "Column does not exist.", status_code=404)
    table = session.scalar(
        select(StructuredTable).where(
            StructuredTable.id == column.table_id,
            StructuredTable.workspace_id == workspace_id,
        )
    )
    if table is None:
        raise StructuredError("column_not_found", "Column does not exist.", status_code=404)
    version = session.scalar(
        select(StructuredDatasetVersion).where(
            StructuredDatasetVersion.id == table.version_id,
            StructuredDatasetVersion.dataset_id == dataset_id,
            StructuredDatasetVersion.workspace_id == workspace_id,
        )
    )
    if version is None:
        raise StructuredError("column_not_found", "Column does not exist.", status_code=404)
    original_role = column.semantic_role
    original_origin = column.semantic_origin
    _apply_role(column, semantic_role)
    if original_role != semantic_role:
        session.add(
            StructuredColumnCorrection(
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                version_id=version.id,
                table_id=table.id,
                column_id=column.id,
                source_name=column.source_name,
                original_role=original_role,
                corrected_role=semantic_role,
                original_origin=original_origin,
                reason=reason.strip() or "Column meaning corrected by a workspace user.",
                provenance=provenance,
            )
        )
    _revalidate_table(session, workspace_id, version, table)
    dataset = _dataset(session, workspace_id, dataset_id)
    dataset.updated_at = datetime.now(timezone.utc)
    session.flush()
    return column, version


def delete_dataset(
    session: Session,
    workspace_id: UUID,
    dataset_id: UUID,
    *,
    temp_root: Path | None = None,
) -> None:
    dataset = _dataset(session, workspace_id, dataset_id)
    versions = list_versions(session, workspace_id, dataset.id)
    keys = [version.storage_key for version in versions]
    session.execute(
        update(StructuredDatasetVersion)
        .where(
            StructuredDatasetVersion.dataset_id == dataset.id,
            StructuredDatasetVersion.workspace_id == workspace_id,
        )
        .values(previous_version_id=None)
    )
    session.flush()
    session.delete(dataset)
    session.flush()
    root = temp_root if temp_root is not None else configured_temp_root()
    for key in keys:
        remove_dataset_files(root, key)


def _accept(filename: str, data: bytes, max_bytes: int) -> str:
    if len(data) > max_bytes:
        raise StructuredError("too_large", "The file is larger than the upload limit.", status_code=413)
    if not data:
        raise StructuredError("empty_file", "The file is empty.", status_code=400)
    return inspect_filename(filename)


def _add_version(
    session: Session,
    dataset: StructuredDataset,
    *,
    filename: str,
    suffix: str,
    data: bytes,
    version_number: int,
    previous_version_id: UUID | None,
) -> StructuredDatasetVersion:
    version_id = uuid4()
    version = StructuredDatasetVersion(
        id=version_id,
        dataset_id=dataset.id,
        workspace_id=dataset.workspace_id,
        version_number=version_number,
        previous_version_id=previous_version_id,
        filename=filename,
        file_type=suffix.removeprefix("."),
        content_type=content_type_for(suffix),
        file_size=len(data),
        checksum=hashlib.sha256(data).hexdigest(),
        storage_key=storage_key_for(dataset.workspace_id, version_id, suffix),
        status=StructuredDatasetStatus.PROCESSING.value,
        error_detail=None,
        is_current=True,
        sheet_count=0,
        row_count=0,
        column_count=0,
        error_count=0,
        warning_count=0,
    )
    session.add(version)
    session.flush()
    return version


def _fill_version(
    session: Session,
    version: StructuredDatasetVersion,
    suffix: str,
    data: bytes,
    temp_root: Path | None,
) -> None:
    root = temp_root if temp_root is not None else configured_temp_root()
    try:
        store_dataset_bytes(root, version.storage_key, data)
        version.status = StructuredDatasetStatus.PROFILING.value
        session.flush()
        with session.begin_nested():
            sheets = parse_upload(suffix, data, Path(version.filename).stem)
            profiles = [profile_sheet(sheet, position) for position, sheet in enumerate(sheets)]
            version.status = StructuredDatasetStatus.VALIDATING.value
            _persist_profiles(session, version, profiles)
        _finish(session, version)
    except StructuredError as exc:
        if exc.status_code:
            remove_dataset_files(root, version.storage_key)
            raise
        logger.warning("structured dataset parse failed id=%s code=%s", version.id, exc.code)
        _mark_failed(session, version, exc.message, exc.code)
    except Exception as exc:
        logger.warning("structured dataset processing failed id=%s error=%s", version.id, type(exc).__name__)
        _mark_failed(session, version, "The dataset could not be processed.", "malformed_file")


def _persist_profiles(session: Session, version: StructuredDatasetVersion, profiles: list[SheetProfile]) -> None:
    if profiles and all(profile.is_empty for profile in profiles):
        profiles = list(profiles)
    prepared: list[tuple[SheetProfile, list[SemanticAssignment]]] = []
    for profile in profiles:
        assignments = [
            assign_role(column.source_name, column.inferred_type, sheet_name=profile.name)
            for column in profile.columns
        ]
        prepared.append((profile, assignments))
    references = collect_reference_keys(
        [
            (profile.name, list(profile.columns), assignments)
            for profile, assignments in prepared
            if profile.columns
        ]
    )
    for profile, assignments in prepared:
        domain, confidence = entity_domain(profile.name, assignments)
        table = StructuredTable(
            version_id=version.id,
            workspace_id=version.workspace_id,
            position=profile.position,
            name=profile.name,
            row_count=profile.row_count,
            column_count=len(profile.columns),
            blank_row_count=profile.blank_row_count,
            is_empty=profile.is_empty,
            suggested_domain=domain,
            domain_confidence=confidence,
        )
        session.add(table)
        session.flush()
        column_rows = [_column_row(version, table, column, assignment) for column, assignment in zip(profile.columns, assignments, strict=True)]
        for column in column_rows:
            session.add(column)
        session.flush()
        _insert_records(session, version, table, profile)
        data_issues = (
            validate_sheet(
                list(profile.columns),
                assignments,
                sheet_name=profile.name,
                references=references,
            )
            if profile.columns
            else []
        )
        _insert_issues(session, version, table, column_rows, [*profile.issues, *data_issues])
    if not profiles or all(profile.is_empty for profile in profiles):
        session.add(
            StructuredIssue(
                version_id=version.id,
                workspace_id=version.workspace_id,
                table_id=None,
                column_id=None,
                row_index=None,
                severity=IssueSeverity.ERROR.value,
                code="empty_workbook",
                message="Every sheet is empty.",
                source_value=None,
            )
        )


def _column_row(
    version: StructuredDatasetVersion,
    table: StructuredTable,
    column: ColumnProfile,
    assignment: SemanticAssignment,
) -> StructuredColumn:
    return StructuredColumn(
        table_id=table.id,
        workspace_id=version.workspace_id,
        ordinal=column.ordinal,
        source_name=column.source_name,
        inferred_type=column.inferred_type,
        semantic_role=assignment.role,
        semantic_confidence=assignment.confidence,
        semantic_origin=assignment.origin,
        validation_status=assignment.validation_status,
        null_count=column.null_count,
        distinct_count=column.distinct_count,
        duplicate_count=column.duplicate_count,
        sample_values=list(column.sample_values),
        min_value=column.min_value,
        max_value=column.max_value,
        candidates=[{"role": item.role, "confidence": item.confidence} for item in assignment.candidates],
    )


def _insert_records(
    session: Session,
    version: StructuredDatasetVersion,
    table: StructuredTable,
    profile: SheetProfile,
) -> None:
    if not profile.columns or profile.row_count == 0:
        return
    payload = [
        {
            "id": uuid4(),
            "workspace_id": version.workspace_id,
            "table_id": table.id,
            "row_index": index,
            "source_values": [column.values[index] for column in profile.columns],
        }
        for index in range(profile.row_count)
    ]
    for start in range(0, len(payload), _INSERT_BATCH):
        session.execute(insert(StructuredRecord), payload[start : start + _INSERT_BATCH])


def _insert_issues(
    session: Session,
    version: StructuredDatasetVersion,
    table: StructuredTable,
    columns: list[StructuredColumn],
    drafts: list[IssueDraft],
) -> None:
    by_ordinal = {column.ordinal: column.id for column in columns}
    if not drafts:
        return
    payload = []
    for draft in drafts:
        column_id = None if draft.column_ordinal is None else by_ordinal.get(draft.column_ordinal)
        payload.append(
            {
                "id": uuid4(),
                "version_id": version.id,
                "workspace_id": version.workspace_id,
                "table_id": table.id,
                "column_id": column_id,
                "row_index": draft.row_index,
                "severity": draft.severity,
                "code": draft.code,
                "message": draft.message,
                "source_value": draft.source_value,
            }
        )
    session.execute(insert(StructuredIssue), payload)


def _finish(session: Session, version: StructuredDatasetVersion) -> None:
    tables = list_tables(session, version.workspace_id, version)
    issues = list_issues(session, version.workspace_id, version)
    errors = sum(issue.severity == IssueSeverity.ERROR.value for issue in issues)
    warnings = sum(issue.severity == IssueSeverity.WARNING.value for issue in issues)
    version.sheet_count = len(tables)
    version.row_count = sum(table.row_count for table in tables)
    version.column_count = sum(table.column_count for table in tables)
    version.error_count = errors
    version.warning_count = warnings
    if errors:
        version.status = StructuredDatasetStatus.FAILED.value
        version.error_detail = f"Validation found {errors} blocking errors."
    else:
        version.status = StructuredDatasetStatus.READY.value
        version.error_detail = None
    session.flush()


def _mark_failed(session: Session, version: StructuredDatasetVersion, message: str, code: str) -> None:
    version.status = StructuredDatasetStatus.FAILED.value
    version.error_detail = message
    version.error_count = 1
    version.warning_count = 0
    session.add(
        StructuredIssue(
            version_id=version.id,
            workspace_id=version.workspace_id,
            table_id=None,
            column_id=None,
            row_index=None,
            severity=IssueSeverity.ERROR.value,
            code=code,
            message=message,
            source_value=None,
        )
    )
    session.flush()


def _revalidate_table(
    session: Session,
    workspace_id: UUID,
    version: StructuredDatasetVersion,
    table: StructuredTable,
) -> None:
    bundles = [_validation_bundle(session, workspace_id, item) for item in list_tables(session, workspace_id, version)]
    current = next(bundle for bundle in bundles if bundle[0].id == table.id)
    _table, columns, profiles, assignments = current
    references = collect_reference_keys(
        [(item.name, profiles_for, assignments_for) for item, _columns, profiles_for, assignments_for in bundles]
    )
    domain, confidence = entity_domain(table.name, assignments)
    table.suggested_domain = domain
    table.domain_confidence = confidence
    session.execute(
        delete(StructuredIssue).where(
            StructuredIssue.table_id == table.id,
            StructuredIssue.workspace_id == workspace_id,
            StructuredIssue.code.in_(DATA_ISSUE_CODES),
        )
    )
    drafts = (
        validate_sheet(profiles, assignments, sheet_name=table.name, references=references) if profiles else []
    )
    _insert_issues(session, version, table, columns, drafts)
    session.flush()
    _finish(session, version)


def _validation_bundle(
    session: Session,
    workspace_id: UUID,
    table: StructuredTable,
) -> tuple[StructuredTable, list[StructuredColumn], list[ColumnProfile], list[SemanticAssignment]]:
    columns = list_columns(session, workspace_id, table)
    records = list(
        session.scalars(
            select(StructuredRecord)
            .where(StructuredRecord.table_id == table.id, StructuredRecord.workspace_id == workspace_id)
            .order_by(StructuredRecord.row_index.asc())
        ).all()
    )
    profiles = [_profile_from_stored(column, records) for column in columns]
    assignments = [_assignment_from_stored(column) for column in columns]
    return table, columns, profiles, assignments


def _profile_from_stored(column: StructuredColumn, records: list[StructuredRecord]) -> ColumnProfile:
    values = tuple(_cell(record, column.ordinal) for record in records)
    from relay.structured.profile import _profile_column

    profile = _profile_column(column.ordinal, column.source_name, values)
    return ColumnProfile(
        ordinal=column.ordinal,
        source_name=column.source_name,
        values=values,
        inferred_type=column.inferred_type,
        null_count=column.null_count,
        distinct_count=column.distinct_count,
        duplicate_count=column.duplicate_count,
        sample_values=tuple(column.sample_values or []),
        min_value=column.min_value,
        max_value=column.max_value,
        date_format=profile.date_format,
    )


def _assignment_from_stored(column: StructuredColumn) -> SemanticAssignment:
    candidates = tuple(
        _candidate(item)
        for item in (column.candidates or [])
        if isinstance(item, dict) and isinstance(item.get("role"), str)
    )
    confidence = None if column.semantic_confidence is None else float(column.semantic_confidence)
    return SemanticAssignment(
        column.semantic_role,
        confidence,
        column.semantic_origin,
        column.validation_status,
        candidates,
    )


def _candidate(item: dict):
    from relay.structured.semantics import RoleCandidate

    return RoleCandidate(item["role"], float(item.get("confidence") or 0))


def _apply_role(column: StructuredColumn, semantic_role: str | None) -> None:
    if semantic_role is None:
        if column.semantic_role and column.semantic_origin == SemanticOrigin.SYSTEM.value:
            candidates = list(column.candidates or [])
            if not any(isinstance(item, dict) and item.get("role") == column.semantic_role for item in candidates):
                candidates.insert(
                    0,
                    {
                        "role": column.semantic_role,
                        "confidence": float(column.semantic_confidence or 0),
                    },
                )
            column.candidates = candidates
        column.semantic_role = None
        column.semantic_confidence = None
        column.semantic_origin = SemanticOrigin.UNRESOLVED.value
        column.validation_status = "unresolved"
        return
    column.semantic_role = semantic_role
    column.semantic_confidence = 1
    column.semantic_origin = SemanticOrigin.USER.value
    column.validation_status = "confirmed"


def _cell(record: StructuredRecord, ordinal: int) -> str:
    values = record.source_values if isinstance(record.source_values, list) else []
    if ordinal >= len(values) or values[ordinal] is None:
        return ""
    return str(values[ordinal])


def _select_table(tables: list[StructuredTable], table_id: UUID | None) -> StructuredTable:
    if table_id is None:
        if len(tables) == 1:
            return tables[0]
        if not tables:
            raise StructuredError("table_not_found", "This dataset has no sheets.", status_code=404)
        raise StructuredError("table_required", "Choose a sheet to preview.", status_code=400)
    for table in tables:
        if table.id == table_id:
            return table
    raise StructuredError("table_not_found", "Sheet does not exist.", status_code=404)


def _dataset(session: Session, workspace_id: UUID, dataset_id: UUID) -> StructuredDataset:
    dataset = session.scalar(
        select(StructuredDataset).where(
            StructuredDataset.id == dataset_id,
            StructuredDataset.workspace_id == workspace_id,
        )
    )
    if dataset is None:
        raise StructuredError("dataset_not_found", "Dataset does not exist.", status_code=404)
    return dataset


def _current_version(session: Session, workspace_id: UUID, dataset_id: UUID) -> StructuredDatasetVersion | None:
    return session.scalar(
        select(StructuredDatasetVersion).where(
            StructuredDatasetVersion.dataset_id == dataset_id,
            StructuredDatasetVersion.workspace_id == workspace_id,
            StructuredDatasetVersion.is_current.is_(True),
        )
    )


def _display_name(filename: str) -> str:
    stem = Path(filename).stem.strip()
    return stem[:255] or "dataset"


def column_view_parts(column: StructuredColumn) -> dict:
    confidence = None if column.semantic_confidence is None else float(column.semantic_confidence)
    return {
        "id": column.id,
        "source_name": column.source_name,
        "ordinal": column.ordinal,
        "inferred_type": column.inferred_type,
        "semantic_role": column.semantic_role,
        "semantic_label": role_label(column.semantic_role),
        "semantic_confidence": confidence,
        "semantic_origin": column.semantic_origin,
        "validation_status": column.validation_status,
        "null_count": column.null_count,
        "distinct_count": column.distinct_count,
        "duplicate_count": column.duplicate_count,
        "sample_values": list(column.sample_values or []),
        "min_value": column.min_value,
        "max_value": column.max_value,
        "candidates": [
            {
                "role": item["role"],
                "label": role_label(item["role"]),
                "confidence": float(item.get("confidence") or 0),
            }
            for item in (column.candidates or [])
            if isinstance(item, dict) and isinstance(item.get("role"), str)
        ],
    }


def table_view_parts(table: StructuredTable) -> dict:
    confidence = None if table.domain_confidence is None else float(table.domain_confidence)
    return {
        "id": table.id,
        "name": table.name,
        "position": table.position,
        "row_count": table.row_count,
        "column_count": table.column_count,
        "blank_row_count": table.blank_row_count,
        "is_empty": table.is_empty,
        "suggested_domain": table.suggested_domain,
        "suggested_domain_label": domain_label(table.suggested_domain),
        "domain_confidence": confidence,
    }

