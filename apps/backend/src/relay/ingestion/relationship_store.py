"""Load one confirmed job and store its relationship snapshot.

The import job row stays locked from the revision read through the
replacement write. The caller commits. A failure before that commit leaves
the previous snapshot in place.
"""

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from relay.ingestion.discover import discover_table
from relay.ingestion.issues import delete_ingestion_issues
from relay.ingestion.parse import parse_csv_bytes, parse_xlsx_bytes
from relay.ingestion.relationship_definitions import recompute_relationship_validation
from relay.ingestion.relationships import resolve_relationships
from relay.ingestion.storage import sha256_hex
from relay.models import (
    DatasetSheet,
    ImportIssue,
    ImportJob,
    ImportRelationshipDefinition,
    ImportRelationshipDetection,
    MappingProfile,
    RelationshipLink,
    RelationshipResolution,
    UploadedDataset,
)
from relay.models.enums import (
    ImportJobStatus,
    IssueOrigin,
    IssueSeverity,
    LinkStatus,
    ResolutionScope,
)
from relay.registry.catalog import SCHEMA_VERSION, get_registry
from relay.schemas.dataset import DiscoveredSheet, RawTable
from relay.schemas.relationships import (
    CandidateEvidence,
    ConfirmedField,
    RelationshipSpec,
    ResolutionResult,
    SourceSheet,
)


class ResolutionError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


@dataclass(frozen=True)
class ResolutionView:
    job_id: UUID
    mapping_revision: int
    mapping_profile_id: UUID
    schema_version: str
    scope: str
    resolved_count: int
    missing_count: int
    ambiguous_count: int
    empty_count: int
    target_absent_count: int
    blocking_count: int
    warning_count: int
    dependency_order: tuple[str, ...]
    self_references: tuple[str, ...]
    entity_cycles: tuple[tuple[str, ...], ...]
    blocked_entities: tuple[str, ...]


def resolve_job(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    temp_root: Path,
    *,
    expected_revision: int | None = None,
) -> ResolutionView:
    """Replace the snapshot for the job's current mapping revision."""

    session.scalar(select(ImportJob.id).where(ImportJob.id == job_id).with_for_update())
    job = _load_job(session, job_id)
    _require_job(job, workspace_id)
    assert job is not None
    status = _text(job.status)
    if status in {ImportJobStatus.COMMITTING.value, ImportJobStatus.COMMITTED.value}:
        raise ResolutionError("mapping_locked", "This import can no longer be resolved.")
    if status != ImportJobStatus.CONFIRMED.value or job.mapping_revision < 1:
        raise ResolutionError("mapping_not_confirmed", "Confirm the import before resolving relationships.")
    profile = job.mapping_profile
    if profile is None or profile.workspace_id != workspace_id or profile.schema_version is None:
        raise ResolutionError("mapping_not_confirmed", "Confirm the import before resolving relationships.")
    if profile.schema_version.version != SCHEMA_VERSION:
        raise ResolutionError(
            "schema_version_mismatch",
            "The confirmed profile is pinned to a different registry version.",
        )
    revision = job.mapping_revision
    if expected_revision is not None and expected_revision != revision:
        raise ResolutionError(
            "mapping_revision_conflict",
            "The mapping revision changed before resolution could be stored.",
        )
    sheets = _source_sheets(job, temp_root)
    result = resolve_relationships(
        sheets,
        _mappings(job),
        get_registry(),
        _candidates(job),
        relationship_specs=_relationship_specs(session, job),
    )
    session.refresh(job)
    if job.mapping_revision != revision:
        raise ResolutionError(
            "mapping_revision_conflict",
            "The mapping revision changed before resolution could be stored.",
        )
    _replace_snapshot(session, job, profile, revision, result)
    return _view(job, profile.schema_version.version, result)


def load_resolution(session: Session, workspace_id: UUID, job_id: UUID) -> RelationshipResolution:
    job = session.scalar(
        select(ImportJob).where(ImportJob.id == job_id, ImportJob.workspace_id == workspace_id)
    )
    if job is None:
        raise ResolutionError("import_not_found", "Import job does not exist.", 404)
    row = session.scalar(
        select(RelationshipResolution)
        .where(
            RelationshipResolution.job_id == job.id,
            RelationshipResolution.workspace_id == workspace_id,
            RelationshipResolution.mapping_revision == job.mapping_revision,
        )
        .options(selectinload(RelationshipResolution.schema_version))
    )
    if row is None:
        raise ResolutionError(
            "relationships_not_resolved",
            "Relationships have not been resolved for the current mapping revision.",
            404,
        )
    return row


def _load_job(session: Session, job_id: UUID) -> ImportJob | None:
    return session.scalars(
        select(ImportJob)
        .where(ImportJob.id == job_id)
        .options(
            selectinload(ImportJob.mapping_profile).selectinload(MappingProfile.field_mappings),
            selectinload(ImportJob.mapping_profile).selectinload(MappingProfile.schema_version),
            selectinload(ImportJob.dataset)
            .selectinload(UploadedDataset.sheets)
            .selectinload(DatasetSheet.outgoing_candidates),
        )
    ).one_or_none()


def _require_job(job: ImportJob | None, workspace_id: UUID) -> None:
    if job is None or job.workspace_id != workspace_id:
        raise ResolutionError("import_not_found", "Import job does not exist.", 404)


def _source_sheets(job: ImportJob, temp_root: Path) -> tuple[SourceSheet, ...]:
    dataset = job.dataset
    if dataset is None:
        raise ResolutionError("source_unavailable", "The uploaded file is not available.")
    path = _stored_file(temp_root, job.workspace_id, job.id, dataset.storage_key)
    data = path.read_bytes()
    digest = sha256_hex(data).lower()
    if digest != job.sha256.lower() or digest != dataset.checksum.lower():
        raise ResolutionError("source_unavailable", "The stored file does not match the uploaded checksum.")
    suffix = path.suffix.lower()
    try:
        if suffix == ".csv":
            tables = (parse_csv_bytes(data, Path(job.filename).stem or "data"),)
        elif suffix == ".xlsx":
            tables = parse_xlsx_bytes(data)
        else:
            raise ResolutionError("source_unavailable", "The stored file is not a CSV or XLSX upload.")
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ResolutionError("source_unavailable", "The stored file could not be read.") from exc
    discovered: dict[str, tuple[DiscoveredSheet, RawTable]] = {}
    for table in tables:
        sheet = discover_table(table)
        if sheet is not None:
            discovered[sheet.name] = (sheet, table)
    stored = {sheet.name: sheet for sheet in dataset.sheets}
    if set(discovered) != set(stored):
        raise ResolutionError("source_unavailable", "The stored file does not match the imported sheets.")
    sources: list[SourceSheet] = []
    for name, (sheet, table) in discovered.items():
        record = stored[name]
        sources.append(
            SourceSheet(
                name=sheet.name,
                classified_entity=record.classified_entity,
                headers=sheet.headers,
                rows=sheet.rows,
                source_rows=sheet.source_rows,
                formula_cells=_formula_cells(table, sheet),
            )
        )
    return tuple(sources)


def _stored_file(temp_root: Path, workspace_id: UUID, job_id: UUID, storage_key: str) -> Path:
    if Path(storage_key).is_absolute() or ".." in Path(storage_key).parts:
        raise ResolutionError("source_unavailable", "The stored file is not available.")
    root = temp_root.resolve()
    base = (root / str(workspace_id) / str(job_id)).resolve()
    path = (root / storage_key).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise ResolutionError("source_unavailable", "The stored file is not available.")
    return path


def _formula_cells(table: RawTable, sheet: DiscoveredSheet) -> frozenset[tuple[int, int]]:
    kept = set(sheet.source_rows)
    width = len(sheet.headers)
    return frozenset(
        (blank.row - 1, blank.column - 1)
        for blank in table.formula_blanks
        if blank.row - 1 in kept and 0 <= blank.column - 1 < width
    )


def _mappings(job: ImportJob) -> tuple[ConfirmedField, ...]:
    profile = job.mapping_profile
    if profile is None:
        return ()
    return tuple(
        ConfirmedField(
            sheet_name=mapping.sheet_name,
            source_field=mapping.source_field,
            canonical_entity=mapping.canonical_entity,
            canonical_field=mapping.canonical_field,
            disposition=_text(mapping.disposition),
        )
        for mapping in profile.field_mappings
    )


def _candidates(job: ImportJob) -> tuple[CandidateEvidence, ...]:
    dataset = job.dataset
    if dataset is None:
        return ()
    names = {sheet.id: sheet.name for sheet in dataset.sheets}
    evidence: list[CandidateEvidence] = []
    for sheet in dataset.sheets:
        for candidate in sheet.outgoing_candidates:
            right = names.get(candidate.right_sheet_id)
            if right is None:
                continue
            evidence.append(
                CandidateEvidence(
                    left_sheet=sheet.name,
                    left_column=candidate.left_column,
                    right_sheet=right,
                    right_column=candidate.right_column,
                    overlap_count=candidate.overlap_count,
                    left_coverage=candidate.left_coverage,
                    right_coverage=candidate.right_coverage,
                )
            )
    return tuple(evidence)


def _replace_snapshot(
    session: Session,
    job: ImportJob,
    profile: MappingProfile,
    revision: int,
    result: ResolutionResult,
) -> RelationshipResolution:
    delete_ingestion_issues(session, job.id, mapping_revision=revision)
    session.execute(
        delete(RelationshipResolution).where(
            RelationshipResolution.job_id == job.id,
            RelationshipResolution.mapping_revision == revision,
        )
    )
    session.flush()
    snapshot = RelationshipResolution(
        job_id=job.id,
        workspace_id=job.workspace_id,
        mapping_revision=revision,
        mapping_profile_id=profile.id,
        schema_version_id=profile.schema_version_id,
        scope=ResolutionScope.DATASET,
        resolved_count=result.resolved_count,
        missing_count=result.missing_count,
        ambiguous_count=result.ambiguous_count,
        empty_count=result.empty_count,
        target_absent_count=result.target_absent_count,
        blocking_count=result.blocking_count,
        warning_count=result.warning_count,
        dependency_order=list(result.dependency_order),
        self_references=list(result.self_references),
        entity_cycles=[list(cycle) for cycle in result.entity_cycles],
        blocked_entities=list(result.blocked_entities),
    )
    session.add(snapshot)
    session.flush()
    for link in result.links:
        session.add(
            RelationshipLink(
                resolution_id=snapshot.id,
                workspace_id=job.workspace_id,
                sheet_name=link.sheet_name,
                source_row=link.source_row,
                source_field=link.source_field,
                source_entity=link.source_entity,
                source_identifier=link.source_identifier,
                canonical_field=link.canonical_field,
                target_entity=link.target_entity,
                reference_value=link.reference_value,
                normalized_value=link.normalized_value,
                status=LinkStatus(link.status),
                target_sheet=link.target_sheet,
                target_source_row=link.target_source_row,
                target_source_identifier=link.target_source_identifier,
                evidence=link.evidence,
            )
        )
    for issue in result.issues:
        session.add(
            ImportIssue(
                job_id=job.id,
                workspace_id=job.workspace_id,
                severity=IssueSeverity(issue.severity),
                sheet_name=issue.sheet_name,
                source_row=issue.source_row,
                field_name=issue.field_name,
                code=issue.code,
                message=issue.message,
                origin=IssueOrigin.RELATIONSHIP_RESOLUTION,
                resolution_id=snapshot.id,
                mapping_revision=revision,
                target_entity=issue.target_entity,
                target_identifier=issue.target_identifier,
            )
        )
    session.flush()
    return snapshot


def _view(job: ImportJob, schema_version: str, result: ResolutionResult) -> ResolutionView:
    profile_id = job.mapping_profile_id
    assert profile_id is not None
    return ResolutionView(
        job_id=job.id,
        mapping_revision=job.mapping_revision,
        mapping_profile_id=profile_id,
        schema_version=schema_version,
        scope=ResolutionScope.DATASET.value,
        resolved_count=result.resolved_count,
        missing_count=result.missing_count,
        ambiguous_count=result.ambiguous_count,
        empty_count=result.empty_count,
        target_absent_count=result.target_absent_count,
        blocking_count=result.blocking_count,
        warning_count=result.warning_count,
        dependency_order=result.dependency_order,
        self_references=result.self_references,
        entity_cycles=result.entity_cycles,
        blocked_entities=result.blocked_entities,
    )


def _text(value: object) -> str:
    return value.value if hasattr(value, "value") else str(value)


def _relationship_specs(session: Session, job: ImportJob) -> tuple[RelationshipSpec, ...] | None:
    """Registry walk when this revision was never detected. Otherwise the saved definitions."""

    detected = session.scalar(
        select(ImportRelationshipDetection.id).where(
            ImportRelationshipDetection.job_id == job.id,
            ImportRelationshipDetection.workspace_id == job.workspace_id,
            ImportRelationshipDetection.mapping_revision == job.mapping_revision,
        )
    )
    if detected is None:
        return None
    recompute_relationship_validation(session, job)
    rows = list(
        session.scalars(
            select(ImportRelationshipDefinition).where(
                ImportRelationshipDefinition.job_id == job.id,
                ImportRelationshipDefinition.workspace_id == job.workspace_id,
                ImportRelationshipDefinition.mapping_revision == job.mapping_revision,
            )
        ).all()
    )
    _require_resolvable_definitions(rows)
    return _specs_for_definitions(rows)


def _require_resolvable_definitions(rows: list[ImportRelationshipDefinition]) -> None:
    for row in rows:
        if _text(row.status) == "suggested":
            raise ResolutionError(
                "relationships_need_review",
                "Review suggested relationships before resolving this import.",
            )
    for row in rows:
        status = _text(row.status)
        role = _text(row.role)
        if status in {"trusted", "approved"} and not _validation_valid(row):
            raise ResolutionError(
                "relationship_invalid",
                "A confirmed relationship is invalid and blocks resolution.",
            )
        if status == "rejected" and role == "direct" and not _validation_valid(row):
            raise ResolutionError(
                "relationship_invalid",
                "A required relationship was rejected and blocks resolution.",
            )


def _specs_for_definitions(rows: list[ImportRelationshipDefinition]) -> tuple[RelationshipSpec, ...]:
    by_id = {row.id: row for row in rows}
    specs: list[RelationshipSpec] = []
    for row in rows:
        role = _text(row.role)
        status = _text(row.status)
        if role == "direct" and status in {"trusted", "approved"} and _validation_valid(row):
            spec = _spec_from_definition(row)
            if spec is not None:
                specs.append(spec)
            continue
        if role != "junction_fk" or row.parent_definition_id is None:
            continue
        parent = by_id.get(row.parent_definition_id)
        if parent is None or _text(parent.status) != "approved":
            continue
        if not _validation_valid(parent) or not _validation_valid(row):
            continue
        spec = _spec_from_definition(row)
        if spec is not None:
            specs.append(spec)
    return tuple(specs)


def _spec_from_definition(row: ImportRelationshipDefinition) -> RelationshipSpec | None:
    if not row.fk_entity or not row.fk_field or not row.referenced_entity or not row.referenced_field:
        return None
    return RelationshipSpec(
        fk_entity=row.fk_entity,
        fk_field=row.fk_field,
        referenced_entity=row.referenced_entity,
        referenced_field=row.referenced_field,
        cardinality=_text(row.cardinality),
        dangling=_text(row.dangling),
        definition_id=row.id,
    )


def _validation_valid(row: ImportRelationshipDefinition) -> bool:
    document = row.validation if isinstance(row.validation, dict) else {}
    return document.get("valid") is True
