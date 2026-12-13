"""Confirm mappings and save immutable workspace profile versions.

Validation finishes before any profile or field-mapping write. Active profile
rows are never updated. A later change is a new draft, then a new version when
that draft is saved with different content.
"""

import json
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from relay.ingestion.drift import structure_document
from relay.ingestion.issues import delete_ingestion_issues
from relay.ingestion.fingerprint import structural_fingerprint
from relay.ingestion.mapping.engine import canonical_type_fit, suggest_mappings
from relay.ingestion.uploads import SavedMappingRecord
from relay.models import (
    ColumnProfile as ColumnProfileRow,
)
from relay.models import (
    ColumnRelationshipCandidate,
    DatasetSheet,
    FieldMapping,
    ImportJob,
    ImportPreview,
    ImportRelationshipDefinition,
    ImportRelationshipDetection,
    MappingProfile,
    RelationshipResolution,
    SchemaVersion,
    UploadedDataset,
    Workspace,
)
from relay.models.enums import (
    FieldDisposition,
    ImportJobStatus,
    MappingOrigin,
    MappingProfileStatus,
)
from relay.registry.catalog import SCHEMA_VERSION, get_registry
from relay.registry.snapshot import registry_document
from relay.schemas.mapping import (
    ColumnProfile,
    FieldSuggestion,
    RelationshipCandidate,
    SheetProfile,
)


class ConfirmationError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


@dataclass(frozen=True)
class MappingDecision:
    sheet_name: str
    source_field: str
    disposition: str
    canonical_field: str | None


@dataclass(frozen=True)
class ConfirmedMappings:
    job_id: UUID
    status: str
    mapping_revision: int
    mapping_profile_id: UUID
    allow_partial: bool
    mappings: tuple[SavedMappingRecord, ...]


@dataclass(frozen=True)
class SheetSuggestionGroup:
    sheet_name: str
    suggestions: tuple[FieldSuggestion, ...]


@dataclass(frozen=True)
class SavedProfile:
    id: UUID
    name: str
    version: int
    status: str
    structural_fingerprint: str
    schema_version: str
    current: bool
    created_at: object
    mappings: tuple[SavedMappingRecord, ...]


@dataclass(frozen=True)
class ProfileSummary:
    id: UUID
    name: str
    version: int
    status: str
    structural_fingerprint: str
    schema_version: str
    current: bool
    created_at: object


def list_suggestions(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
) -> tuple[SheetSuggestionGroup, ...]:
    job = _load_job(session, job_id, lock=False)
    _require_job(job, workspace_id)
    return tuple(
        SheetSuggestionGroup(profile.sheet_name, tuple(suggest_mappings(profile)))
        for profile in _sheet_profiles(_sheets(job))
    )


def confirm_mappings(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    decisions: tuple[MappingDecision, ...],
    allow_partial: bool,
) -> ConfirmedMappings:
    job = _load_job(session, job_id, lock=True)
    _require_job(job, workspace_id)
    if _text(job.status) in {ImportJobStatus.COMMITTING.value, ImportJobStatus.COMMITTED.value}:
        raise ConfirmationError(
            "mapping_locked",
            "This import can no longer be confirmed.",
            409,
        )
    sheets = _sheets(job)
    profiles = _sheet_profiles(sheets)
    suggestions = {
        profile.sheet_name: suggest_mappings(profile)
        for profile in profiles
    }
    columns = {
        profile.sheet_name: {column.source_name: column for column in profile.columns}
        for profile in profiles
    }
    _validate_decisions(decisions, profiles, columns)
    compared = _active_profile(job)
    saved_rows = {
        (mapping.sheet_name, mapping.source_field): mapping
        for mapping in (compared.field_mappings if compared is not None else ())
    }
    schema_version = ensure_schema_version(session)
    structure = _structure(sheets)
    fingerprint = _fingerprint(sheets)
    provenance = _assist_provenance(session, job)
    draft = _draft_for(session, job, workspace_id, schema_version.id, structure, fingerprint)
    _replace_mappings(session, draft, decisions, sheets, suggestions, saved_rows, provenance)
    job.mapping_profile = draft
    job.status = ImportJobStatus.CONFIRMED
    job.allow_partial = allow_partial
    job.mapping_revision = job.mapping_revision + 1
    delete_ingestion_issues(session, job.id)
    session.execute(delete(ImportPreview).where(ImportPreview.job_id == job.id))
    session.execute(delete(RelationshipResolution).where(RelationshipResolution.job_id == job.id))
    # The revision is discarded, so parents and adopted legs are deleted together.
    # prior_direct is not restored onto a new mapping revision.
    session.execute(
        delete(ImportRelationshipDefinition).where(ImportRelationshipDefinition.job_id == job.id)
    )
    session.execute(
        delete(ImportRelationshipDetection).where(ImportRelationshipDetection.job_id == job.id)
    )
    _flush(session)
    stored = tuple(_record(mapping) for mapping in draft.field_mappings)
    return ConfirmedMappings(
        job_id=job.id,
        status=_text(job.status),
        mapping_revision=job.mapping_revision,
        mapping_profile_id=draft.id,
        allow_partial=job.allow_partial,
        mappings=stored,
    )


def apply_saved_profile(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    profile_id: UUID,
) -> ConfirmedMappings:
    """Confirm a job from a saved profile when the file still matches that profile."""

    job = _load_job(session, job_id, lock=False)
    _require_job(job, workspace_id)
    profile = session.scalars(
        select(MappingProfile)
        .where(MappingProfile.id == profile_id)
        .options(selectinload(MappingProfile.field_mappings))
    ).one_or_none()
    if (
        profile is None
        or profile.workspace_id != workspace_id
        or _text(profile.status) != MappingProfileStatus.ACTIVE.value
    ):
        raise ConfirmationError("profile_not_found", "Mapping profile does not exist.", 404)
    sheets = _sheets(job)
    if profile.structural_fingerprint != _fingerprint(sheets):
        raise ConfirmationError(
            "profile_mismatch",
            "This profile does not match the shape of this file.",
            409,
        )
    from relay.ingestion.drift import compare_structure

    if not isinstance(profile.structure, dict) or compare_structure(profile.structure, _structure(sheets)):
        raise ConfirmationError(
            "profile_drift",
            "This file changed since the profile was saved.",
            409,
        )
    decisions = tuple(
        MappingDecision(
            sheet_name=mapping.sheet_name,
            source_field=mapping.source_field,
            disposition=_text(mapping.disposition),
            canonical_field=mapping.canonical_field if _text(mapping.disposition) == "map" else None,
        )
        for mapping in profile.field_mappings
    )
    return confirm_mappings(session, workspace_id, job_id, decisions, allow_partial=False)


def save_mapping_profile(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    name: str,
) -> SavedProfile:
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 200:
        raise ConfirmationError("invalid_mapping", "Profile name is required.")
    _lock_workspace(session, workspace_id)
    job = _load_job(session, job_id, lock=True)
    _require_job(job, workspace_id)
    if _text(job.status) != ImportJobStatus.CONFIRMED.value:
        raise ConfirmationError(
            "mapping_not_confirmed",
            "Confirm the import before saving a profile.",
            409,
        )
    draft = job.mapping_profile
    if (
        draft is None
        or draft.workspace_id != workspace_id
        or _text(draft.status) != MappingProfileStatus.DRAFT.value
    ):
        raise ConfirmationError(
            "mapping_not_confirmed",
            "Confirm the import before saving a profile.",
            409,
        )
    _lock_named_profiles(session, workspace_id, cleaned)
    existing = list(
        session.scalars(
            select(MappingProfile)
            .where(
                MappingProfile.workspace_id == workspace_id,
                MappingProfile.name == cleaned,
                MappingProfile.status == MappingProfileStatus.ACTIVE,
            )
            .options(selectinload(MappingProfile.field_mappings))
            .order_by(MappingProfile.version.desc())
        ).all()
    )
    match = next((profile for profile in existing if _same_content(profile, draft)), None)
    if match is not None:
        job.mapping_profile = match
        _flush(session)
        session.delete(draft)
        _flush(session)
        saved = match
    elif not existing:
        draft.name = cleaned
        draft.status = MappingProfileStatus.ACTIVE
        draft.version = 1
        _flush(session)
        saved = draft
    else:
        saved = _next_version(session, job, draft, cleaned, existing[0].version + 1)
    session.refresh(saved)
    highest = max((profile.version for profile in existing), default=saved.version)
    return _saved_profile(
        saved,
        current=saved.version == max(highest, saved.version),
        mappings=tuple(_record(item) for item in saved.field_mappings),
    )


def list_mapping_profiles(session: Session, workspace_id: UUID) -> tuple[ProfileSummary, ...]:
    rows = list(
        session.scalars(
            select(MappingProfile)
            .where(
                MappingProfile.workspace_id == workspace_id,
                MappingProfile.status == MappingProfileStatus.ACTIVE,
            )
            .options(selectinload(MappingProfile.schema_version))
            .order_by(MappingProfile.name, MappingProfile.version.desc())
        ).all()
    )
    latest: dict[str, int] = {}
    for row in rows:
        latest[row.name] = max(row.version, latest.get(row.name, 0))
    return tuple(
        ProfileSummary(
            id=row.id,
            name=row.name,
            version=row.version,
            status=_text(row.status),
            structural_fingerprint=row.structural_fingerprint,
            schema_version=row.schema_version.version,
            current=row.version == latest[row.name],
            created_at=row.created_at,
        )
        for row in rows
    )


def ensure_schema_version(session: Session) -> SchemaVersion:
    existing = session.scalar(select(SchemaVersion).where(SchemaVersion.version == SCHEMA_VERSION))
    if existing is not None:
        return existing
    row = SchemaVersion(version=SCHEMA_VERSION, document=registry_document(get_registry()))
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError:
        existing = session.scalar(select(SchemaVersion).where(SchemaVersion.version == SCHEMA_VERSION))
        if existing is None:
            raise
        return existing
    return row


def _validate_decisions(
    decisions: tuple[MappingDecision, ...],
    profiles: list[SheetProfile],
    columns: dict[str, dict[str, ColumnProfile]],
) -> None:
    expected = {
        (profile.sheet_name, column.source_name)
        for profile in profiles
        for column in profile.columns
    }
    if not expected:
        raise ConfirmationError("invalid_mapping", "The import has no source columns.")
    provided = [(decision.sheet_name, decision.source_field) for decision in decisions]
    if len(provided) != len(set(provided)):
        raise ConfirmationError("invalid_mapping", "Each source column needs one decision.")
    provided_keys = set(provided)
    if provided_keys != expected:
        missing = expected - provided_keys
        unknown = provided_keys - expected
        if missing:
            sheet_name, source_field = sorted(missing)[0]
            raise ConfirmationError(
                "invalid_mapping",
                f"Column {source_field!r} on sheet {sheet_name!r} has no decision.",
            )
        sheet_name, source_field = sorted(unknown)[0]
        raise ConfirmationError(
            "invalid_mapping",
            f"Column {source_field!r} on sheet {sheet_name!r} is not in the import.",
        )
    entities = {profile.sheet_name: profile.classified_entity for profile in profiles}
    claimed: set[tuple[str, str]] = set()
    registry = get_registry()
    for decision in decisions:
        disposition = decision.disposition
        if disposition not in {item.value for item in FieldDisposition}:
            raise ConfirmationError("invalid_mapping", f"Disposition {disposition!r} is not valid.")
        if disposition == FieldDisposition.MAP.value:
            if not decision.canonical_field:
                raise ConfirmationError("invalid_mapping", "A map decision requires a canonical field.")
        elif decision.canonical_field is not None:
            raise ConfirmationError(
                "invalid_mapping",
                f"A {disposition} decision cannot set a canonical field.",
            )
        entity_key = entities[decision.sheet_name]
        if disposition != FieldDisposition.MAP.value:
            continue
        if not entity_key:
            raise ConfirmationError(
                "invalid_mapping",
                f"Sheet {decision.sheet_name!r} has no classified entity.",
            )
        try:
            entity = registry.entity_for(entity_key)
            field = entity.field_for(decision.canonical_field or "")
        except KeyError:
            raise ConfirmationError(
                "invalid_mapping",
                f"Canonical field {decision.canonical_field!r} is not on {entity_key}.",
            ) from None
        claim = (decision.sheet_name, decision.canonical_field or "")
        if claim in claimed:
            raise ConfirmationError(
                "invalid_mapping",
                f"Canonical field {decision.canonical_field!r} is already mapped on {decision.sheet_name!r}.",
            )
        claimed.add(claim)
        column = columns[decision.sheet_name][decision.source_field]
        if canonical_type_fit(column, field) == "severe":
            raise ConfirmationError(
                "invalid_mapping",
                (
                    f"Column {decision.source_field!r} is incompatible with "
                    f"canonical field {decision.canonical_field!r}."
                ),
            )


def _replace_mappings(
    session: Session,
    draft: MappingProfile,
    decisions: tuple[MappingDecision, ...],
    sheets: list[DatasetSheet],
    suggestions: dict[str, list[FieldSuggestion]],
    saved_rows: dict[tuple[str, str], FieldMapping],
    provenance: object | None = None,
) -> None:
    entities = {sheet.name: sheet.classified_entity for sheet in sheets}
    previous_rows = {
        (mapping.sheet_name, mapping.source_field): mapping
        for mapping in list(draft.field_mappings)
    }
    session.execute(delete(FieldMapping).where(FieldMapping.profile_id == draft.id))
    session.expire(draft, ["field_mappings"])
    _flush(session)
    for decision in decisions:
        group = suggestions[decision.sheet_name]
        highest = _highest(group, decision.source_field)
        matched = _matching_suggestion(group, decision)
        saved = saved_rows.get((decision.sheet_name, decision.source_field))
        if saved is not None and _same_decision(saved, decision):
            origin = MappingOrigin.PROFILE
            rank_score = saved.rank_score
            explanation = _explanation(saved.explanation)
            transform = saved.transform_spec
        elif matched is not None:
            origin = (
                MappingOrigin.SYNONYM
                if highest is not None and _same_suggestion(highest, decision)
                else MappingOrigin.HUMAN
            )
            rank_score = matched.confidence
            explanation = list(matched.explanation)
            transform = matched.transform
        else:
            previous = previous_rows.get((decision.sheet_name, decision.source_field))
            origin = (
                MappingOrigin.LLM
                if _decision_uses_llm(provenance, decision, previous)
                else MappingOrigin.HUMAN
            )
            rank_score = highest.confidence if highest is not None else 0.0
            explanation = list(highest.explanation) if highest is not None else ["no generated suggestion"]
            transform = None
        session.add(
            FieldMapping(
                profile_id=draft.id,
                sheet_name=decision.sheet_name,
                source_field=decision.source_field,
                canonical_entity=entities[decision.sheet_name],
                canonical_field=decision.canonical_field if decision.disposition == FieldDisposition.MAP.value else None,
                disposition=FieldDisposition(decision.disposition),
                transform_spec=transform,
                rank_score=rank_score,
                explanation=explanation,
                origin=origin,
            )
        )


def _assist_provenance(session: Session, job: ImportJob) -> object:
    from relay.ingestion.assist.service import load_confirmation_provenance

    return load_confirmation_provenance(session, job)


def _decision_uses_llm(provenance: object, decision: MappingDecision, previous: FieldMapping | None) -> bool:
    from relay.ingestion.assist.service import establishes_llm

    if provenance is None:
        return False
    previous_same = previous is not None and _same_decision(previous, decision)
    return establishes_llm(
        context=provenance.context,
        runs=provenance.runs,
        handoff_for_run=lambda run: provenance.handoffs[run.attempt_number],
        sheet_name=decision.sheet_name,
        source_field=decision.source_field,
        disposition=decision.disposition,
        canonical_field=decision.canonical_field,
        previous_origin=_text(previous.origin) if previous is not None else None,
        previous_same_decision=previous_same,
    )


def _draft_for(
    session: Session,
    job: ImportJob,
    workspace_id: UUID,
    schema_version_id: UUID,
    structure: dict,
    fingerprint: str,
) -> MappingProfile:
    current = job.mapping_profile
    if (
        current is not None
        and current.workspace_id == workspace_id
        and _text(current.status) == MappingProfileStatus.DRAFT.value
    ):
        current.structural_fingerprint = fingerprint
        current.structure = structure
        current.schema_version_id = schema_version_id
        return current
    draft = MappingProfile(
        workspace_id=workspace_id,
        name=f"job:{job.id}",
        version=1,
        status=MappingProfileStatus.DRAFT,
        schema_version_id=schema_version_id,
        structural_fingerprint=fingerprint,
        structure=structure,
    )
    session.add(draft)
    _flush(session)
    return draft


def _next_version(
    session: Session,
    job: ImportJob,
    draft: MappingProfile,
    name: str,
    version: int,
) -> MappingProfile:
    created = MappingProfile(
        workspace_id=draft.workspace_id,
        name=name,
        version=version,
        status=MappingProfileStatus.ACTIVE,
        schema_version_id=draft.schema_version_id,
        structural_fingerprint=draft.structural_fingerprint,
        structure=draft.structure,
    )
    session.add(created)
    _flush(session)
    for mapping in list(draft.field_mappings):
        session.add(
            FieldMapping(
                profile_id=created.id,
                sheet_name=mapping.sheet_name,
                source_field=mapping.source_field,
                canonical_entity=mapping.canonical_entity,
                canonical_field=mapping.canonical_field,
                disposition=mapping.disposition,
                transform_spec=mapping.transform_spec,
                rank_score=mapping.rank_score,
                explanation=list(mapping.explanation) if isinstance(mapping.explanation, list) else mapping.explanation,
                origin=mapping.origin,
            )
        )
    job.mapping_profile = created
    _flush(session)
    session.delete(draft)
    _flush(session)
    return created


def _load_job(session: Session, job_id: UUID, *, lock: bool) -> ImportJob | None:
    if lock:
        session.scalar(select(ImportJob.id).where(ImportJob.id == job_id).with_for_update())
    return session.scalars(
        select(ImportJob)
        .where(ImportJob.id == job_id)
        .options(
            selectinload(ImportJob.mapping_profile).selectinload(MappingProfile.field_mappings),
            selectinload(ImportJob.dataset)
            .selectinload(UploadedDataset.sheets)
            .selectinload(DatasetSheet.column_profiles),
            selectinload(ImportJob.dataset)
            .selectinload(UploadedDataset.sheets)
            .selectinload(DatasetSheet.outgoing_candidates)
            .selectinload(ColumnRelationshipCandidate.right_sheet),
        )
    ).one_or_none()


def _require_job(job: ImportJob | None, workspace_id: UUID) -> None:
    if job is None or job.workspace_id != workspace_id:
        raise ConfirmationError("import_not_found", "Import job does not exist.", 404)


def _sheets(job: ImportJob) -> list[DatasetSheet]:
    dataset = job.dataset
    if dataset is None:
        return []
    return list(dataset.sheets)


def _sheet_profiles(sheets: list[DatasetSheet]) -> list[SheetProfile]:
    return [_sheet_profile(sheet) for sheet in sheets]


def _sheet_profile(sheet: DatasetSheet) -> SheetProfile:
    columns = tuple(
        _column_profile(column)
        for column in sorted(sheet.column_profiles, key=lambda column: column.ordinal)
    )
    candidates = tuple(
        _candidate(sheet, candidate)
        for candidate in sorted(sheet.outgoing_candidates, key=lambda item: (item.left_column, item.right_column))
    )
    return SheetProfile(
        sheet_name=sheet.name,
        classified_entity=sheet.classified_entity,
        row_count=sheet.row_count,
        columns=columns,
        relationship_candidates=candidates,
    )


def _column_profile(column: ColumnProfileRow) -> ColumnProfile:
    return ColumnProfile(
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


def _candidate(sheet: DatasetSheet, candidate: ColumnRelationshipCandidate) -> RelationshipCandidate:
    right_name = candidate.right_sheet.name if candidate.right_sheet is not None else sheet.name
    kind = candidate.kind.value if hasattr(candidate.kind, "value") else str(candidate.kind)
    return RelationshipCandidate(
        left_column=candidate.left_column,
        right_column=candidate.right_column,
        right_sheet=right_name,
        overlap_count=candidate.overlap_count,
        left_coverage=candidate.left_coverage,
        right_coverage=candidate.right_coverage,
        kind=kind,
    )


def _structure(sheets: list[DatasetSheet]) -> dict:
    sheet_rows = []
    candidates = []
    for sheet in sheets:
        columns = sorted(sheet.column_profiles, key=lambda column: column.ordinal)
        sheet_rows.append(
            (
                sheet.name,
                sheet.classified_entity,
                [(column.source_name, column.inferred_type) for column in columns],
            )
        )
        for candidate in sheet.outgoing_candidates:
            right_name = candidate.right_sheet.name if candidate.right_sheet is not None else sheet.name
            kind = candidate.kind.value if hasattr(candidate.kind, "value") else str(candidate.kind)
            candidates.append((sheet.name, candidate.left_column, right_name, candidate.right_column, kind))
    return structure_document(sheet_rows, candidates)


def _fingerprint(sheets: list[DatasetSheet]) -> str:
    return structural_fingerprint(
        (
            sheet.name,
            [column.source_name for column in sorted(sheet.column_profiles, key=lambda column: column.ordinal)],
        )
        for sheet in sheets
    )


def _active_profile(job: ImportJob) -> MappingProfile | None:
    profile = job.mapping_profile
    if profile is None or profile.workspace_id != job.workspace_id:
        return None
    if _text(profile.status) != MappingProfileStatus.ACTIVE.value:
        return None
    return profile


def _highest(suggestions: list[FieldSuggestion], source_field: str) -> FieldSuggestion | None:
    matches = [suggestion for suggestion in suggestions if suggestion.source_field == source_field]
    if not matches:
        return None
    return max(matches, key=lambda suggestion: suggestion.confidence)


def _matching_suggestion(
    suggestions: list[FieldSuggestion],
    decision: MappingDecision,
) -> FieldSuggestion | None:
    matches = [
        suggestion
        for suggestion in suggestions
        if suggestion.source_field == decision.source_field and _same_suggestion(suggestion, decision)
    ]
    if not matches:
        return None
    return max(matches, key=lambda suggestion: suggestion.confidence)


def _same_suggestion(suggestion: FieldSuggestion, decision: MappingDecision) -> bool:
    return (
        suggestion.disposition.value == decision.disposition
        and suggestion.canonical_field == decision.canonical_field
    )


def _same_decision(mapping: FieldMapping, decision: MappingDecision) -> bool:
    return _text(mapping.disposition) == decision.disposition and mapping.canonical_field == decision.canonical_field


def _same_content(left: MappingProfile, right: MappingProfile) -> bool:
    return _signature(left) == _signature(right)


def _signature(profile: MappingProfile) -> tuple:
    mappings = tuple(
        sorted(
            (
                mapping.sheet_name,
                mapping.source_field,
                mapping.canonical_entity,
                mapping.canonical_field,
                _text(mapping.disposition),
                mapping.transform_spec,
            )
            for mapping in profile.field_mappings
        )
    )
    structure = json.dumps(profile.structure or {}, sort_keys=True, separators=(",", ":"))
    return (profile.structural_fingerprint, structure, mappings)


def _lock_workspace(session: Session, workspace_id: UUID) -> None:
    session.scalar(select(Workspace.id).where(Workspace.id == workspace_id).with_for_update())


def _lock_named_profiles(session: Session, workspace_id: UUID, name: str) -> None:
    session.execute(
        select(MappingProfile.id)
        .where(MappingProfile.workspace_id == workspace_id, MappingProfile.name == name)
        .with_for_update()
    )


def _flush(session: Session) -> None:
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        if _version_conflict(exc):
            raise ConfirmationError(
                "profile_version_conflict",
                "A profile version with this name already exists.",
                409,
            ) from exc
        raise


def _version_conflict(exc: IntegrityError) -> bool:
    message = str(exc.orig).lower() if exc.orig is not None else str(exc).lower()
    return "uq_mapping_profiles_workspace_name_version" in message


def _saved_profile(
    profile: MappingProfile,
    *,
    current: bool,
    mappings: tuple[SavedMappingRecord, ...],
) -> SavedProfile:
    schema_version = profile.schema_version.version if profile.schema_version is not None else ""
    if not schema_version:
        schema_version = SCHEMA_VERSION
    return SavedProfile(
        id=profile.id,
        name=profile.name,
        version=profile.version,
        status=_text(profile.status),
        structural_fingerprint=profile.structural_fingerprint,
        schema_version=schema_version,
        current=current,
        created_at=profile.created_at,
        mappings=mappings,
    )


def _record(mapping: FieldMapping) -> SavedMappingRecord:
    return SavedMappingRecord(
        sheet_name=mapping.sheet_name,
        source_field=mapping.source_field,
        canonical_entity=mapping.canonical_entity,
        canonical_field=mapping.canonical_field,
        disposition=_text(mapping.disposition),
        transform=mapping.transform_spec,
        rank_score=mapping.rank_score,
        explanation=_explanation(mapping.explanation),
        origin=_text(mapping.origin),
    )


def _explanation(value: object) -> tuple[str, ...]:
    if isinstance(value, list):
        return tuple(str(item) for item in value)
    return (str(value),)


def _text(value: object) -> str:
    return value.value if hasattr(value, "value") else str(value)
