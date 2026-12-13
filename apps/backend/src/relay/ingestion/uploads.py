"""Persist an analyzed upload and compare an optional saved profile.

Suggestions are returned to the caller. They are not stored as field mappings
until a later confirmation step.
"""

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from relay.ingestion.drift import DriftItem, compare_structure, structure_from_analysis
from relay.ingestion.fingerprint import structural_fingerprint
from relay.ingestion.pipeline import UploadAnalysis, analyze_upload
from relay.ingestion.storage import (
    StorageError,
    discard_upload,
    inspect_filename,
    media_type_for,
    sha256_hex,
    write_upload,
)
from relay.models import (
    ColumnProfile,
    ColumnRelationshipCandidate,
    DatasetSheet,
    FieldMapping,
    ImportJob,
    MappingProfile,
    UploadedDataset,
)
from relay.models.enums import CandidateKind, ImportJobStatus, MappingProfileStatus
from relay.schemas.mapping import RelationshipCandidate


@dataclass(frozen=True)
class SavedMappingRecord:
    sheet_name: str
    source_field: str
    canonical_entity: str | None
    canonical_field: str | None
    disposition: str
    transform: str | None
    rank_score: float
    explanation: tuple[str, ...]
    origin: str


@dataclass(frozen=True)
class AcceptedUpload:
    job_id: UUID
    status: str
    filename: str
    sha256: str
    size: int
    media_type: str
    structural_fingerprint: str
    mapping_profile_id: UUID | None
    fingerprint_matches: bool | None
    analysis: UploadAnalysis
    saved_mappings: tuple[SavedMappingRecord, ...]
    drift: tuple[DriftItem, ...]


def accept_upload(
    session: Session,
    *,
    workspace_id: UUID,
    filename: str,
    data: bytes,
    profile_id: UUID | None,
    temp_root: Path,
    max_bytes: int,
) -> AcceptedUpload:
    suffix = inspect_filename(filename)
    if len(data) > max_bytes:
        raise StorageError("too_large", "The file is larger than the upload limit.")
    if not data:
        raise StorageError("empty_file", "The file is empty.")

    analysis = analyze_upload(data, suffix, Path(filename).stem)
    _reject_long_names(analysis)
    fingerprint = analysis.fingerprint()
    profile, matches, saved, drift = _profile_comparison(
        session,
        workspace_id,
        profile_id,
        fingerprint,
        analysis,
    )
    status = ImportJobStatus.NEEDS_REVIEW if matches is False or drift else ImportJobStatus.RECEIVED

    job_id = uuid4()
    path, storage_key = write_upload(temp_root, str(workspace_id), str(job_id), suffix, data)
    try:
        job = ImportJob(
            id=job_id,
            workspace_id=workspace_id,
            status=status,
            filename=filename,
            sha256=sha256_hex(data),
            mapping_profile_id=profile.id if profile is not None else None,
            mapping_revision=0,
            allow_partial=False,
        )
        session.add(job)
        session.flush()
        dataset = UploadedDataset(
            job_id=job.id,
            storage_key=storage_key,
            media_type=media_type_for(suffix),
            size=len(data),
            checksum=job.sha256,
        )
        session.add(dataset)
        session.flush()
        _persist_sheets(session, dataset, analysis)
        session.flush()
        if profile is not None and matches is True and not drift and _profile_covers(profile, analysis):
            from relay.ingestion.confirmation import apply_saved_profile

            apply_saved_profile(session, workspace_id, job.id, profile.id)
            session.refresh(job)
            status = _value(job.status)
    except Exception:
        discard_upload(path)
        raise

    return AcceptedUpload(
        job_id=job.id,
        status=_value(job.status),
        filename=job.filename,
        sha256=job.sha256,
        size=len(data),
        media_type=dataset.media_type,
        structural_fingerprint=fingerprint,
        mapping_profile_id=profile.id if profile is not None else None,
        fingerprint_matches=matches,
        analysis=analysis,
        saved_mappings=saved,
        drift=drift,
    )


def _profile_comparison(
    session: Session,
    workspace_id: UUID,
    profile_id: UUID | None,
    fingerprint: str,
    analysis: UploadAnalysis,
) -> tuple[MappingProfile | None, bool | None, tuple[SavedMappingRecord, ...], tuple[DriftItem, ...]]:
    if profile_id is None:
        return None, None, (), ()
    profile = session.scalars(
        select(MappingProfile)
        .where(MappingProfile.id == profile_id)
        .options(selectinload(MappingProfile.field_mappings))
    ).one_or_none()
    if profile is None or profile.workspace_id != workspace_id:
        raise StorageError("profile_not_found", "Mapping profile does not exist.")
    if _value(profile.status) != MappingProfileStatus.ACTIVE.value:
        raise StorageError("profile_not_found", "Mapping profile does not exist.")
    matches = profile.structural_fingerprint == fingerprint
    saved = tuple(_saved(mapping) for mapping in profile.field_mappings)
    drift = compare_structure(profile.structure, structure_from_analysis(analysis))
    return profile, matches, saved, drift


def _profile_covers(profile: MappingProfile, analysis: UploadAnalysis) -> bool:
    expected = {
        (sheet.assessment.profile.sheet_name, column.source_name)
        for sheet in analysis.sheets
        for column in sheet.assessment.profile.columns
    }
    provided = {(mapping.sheet_name, mapping.source_field) for mapping in profile.field_mappings}
    return bool(expected) and provided == expected


def _saved(mapping: FieldMapping) -> SavedMappingRecord:
    explanation = mapping.explanation if isinstance(mapping.explanation, list) else [mapping.explanation]
    return SavedMappingRecord(
        sheet_name=mapping.sheet_name,
        source_field=mapping.source_field,
        canonical_entity=mapping.canonical_entity,
        canonical_field=mapping.canonical_field,
        disposition=_value(mapping.disposition),
        transform=mapping.transform_spec,
        rank_score=mapping.rank_score,
        explanation=tuple(str(item) for item in explanation),
        origin=_value(mapping.origin),
    )


def _persist_sheets(session: Session, dataset: UploadedDataset, analysis: UploadAnalysis) -> None:
    rows: dict[str, DatasetSheet] = {}
    for sheet in analysis.sheets:
        profile = sheet.assessment.profile
        row = DatasetSheet(
            dataset_id=dataset.id,
            name=profile.sheet_name,
            row_count=profile.row_count or 0,
            column_count=len(tuple(profile.columns)),
            header_row=sheet.assessment.header_row,
            classified_entity=profile.classified_entity,
            classification_rank=sheet.assessment.classification_rank,
        )
        session.add(row)
        rows[profile.sheet_name] = row
    session.flush()
    for sheet in analysis.sheets:
        profile = sheet.assessment.profile
        row = rows[profile.sheet_name]
        for column in profile.columns:
            session.add(
                ColumnProfile(
                    sheet_id=row.id,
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
            )
        for candidate in profile.relationship_candidates:
            right_name = candidate.right_sheet or profile.sheet_name
            right = rows.get(right_name)
            if right is None:
                continue
            session.add(_candidate_row(row.id, right.id, row.dataset_id, candidate))


def _candidate_row(
    left_sheet_id: UUID,
    right_sheet_id: UUID,
    dataset_id: UUID,
    candidate: RelationshipCandidate,
) -> ColumnRelationshipCandidate:
    return ColumnRelationshipCandidate(
        dataset_id=dataset_id,
        left_sheet_id=left_sheet_id,
        right_sheet_id=right_sheet_id,
        left_column=candidate.left_column,
        right_column=candidate.right_column,
        overlap_count=candidate.overlap_count,
        left_coverage=candidate.left_coverage,
        right_coverage=candidate.right_coverage,
        kind=CandidateKind.IDENTIFIER_REFERENCE,
    )


def _reject_long_names(analysis: UploadAnalysis) -> None:
    for sheet in analysis.sheets:
        profile = sheet.assessment.profile
        if len(profile.sheet_name) > 255:
            raise StorageError("header_too_long", "A sheet name is longer than 255 characters.")
        for column in profile.columns:
            if len(column.source_name) > 255:
                raise StorageError("header_too_long", "A column name is longer than 255 characters.")
        for candidate in profile.relationship_candidates:
            if len(candidate.left_column) > 255 or len(candidate.right_column) > 255:
                raise StorageError("header_too_long", "A column name is longer than 255 characters.")


def _value(member: object) -> str:
    return member.value if hasattr(member, "value") else str(member)
