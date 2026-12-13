"""Detect and edit relationship definitions for one confirmed mapping revision.

Detection writes detection and definition rows. It does not resolve cells,
build a preview, or adopt junction legs. A many-to-many parent is a user
decision. Detection never inserts one, and it never rewrites an attached leg
except to refresh that leg's evidence.

``fk_entity`` has to equal the parent ``junction_entity``. A check constraint
cannot see both rows. Detection does not rewrite a mismatched attachment
and does not describe that mismatch as a missing field.

The load and save functions behind the definition HTTP API live here too.
They do not resolve cells. ``recompute_relationship_validation`` rebuilds
each row's validation from the registry, the confirmed mapping, and the
current relationship state. Detection still adds or removes only
``junction_field_missing`` and leaves every other stored issue alone.
"""

from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from uuid import UUID, uuid4

from sqlalchemy import UniqueConstraint, delete, select
from sqlalchemy.orm import Session, selectinload

from relay.models import (
    ColumnRelationshipCandidate,
    DatasetSheet,
    FieldMapping,
    ImportJob,
    ImportRelationshipDefinition,
    ImportRelationshipDetection,
    MappingProfile,
    RelationshipResolution,
    UploadedDataset,
)
from relay.models.base import Base
from relay.models.enums import (
    CandidateKind,
    FieldDisposition,
    ImportJobStatus,
    RelationshipCardinality,
    RelationshipConfirmation,
    RelationshipDangling,
    RelationshipDefinitionOrigin,
    RelationshipDefinitionRole,
    RelationshipDefinitionStatus,
)
from relay.registry.catalog import SCHEMA_VERSION, get_registry
from relay.registry.names import normalize_name
from relay.registry.types import (
    CanonicalEntity,
    CanonicalField,
    FieldType,
    IdentifierRole,
    Registry,
    Relationship,
)


class RelationshipDetectionError(Exception):
    """The job cannot be detected. Nothing was written."""

    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


@dataclass(frozen=True)
class DetectionResult:
    """The detection row for this job's current mapping revision."""

    job_id: UUID
    workspace_id: UUID
    mapping_revision: int
    detection_id: UUID


# Operational foreign-key names are evidence. They do not invent edges.
_OPERATIONAL_FOREIGN_KEYS: dict[tuple[str, str, str, str], str] = {
    ("employee", "manager_id", "employee", "employee_id"): (
        "fk_employees_manager_workspace_employees"
    ),
    ("hr_request", "employee_id", "employee", "employee_id"): (
        "fk_hr_requests_employee_workspace_employees"
    ),
    ("vendor_ticket", "vendor_id", "vendor", "vendor_id"): (
        "fk_vendor_tickets_vendor_workspace_vendors"
    ),
    ("vendor_ticket", "assignee_employee_id", "employee", "employee_id"): (
        "fk_vendor_tickets_assignee_workspace_employees"
    ),
    ("expense_claim", "employee_id", "employee", "employee_id"): (
        "fk_expense_claims_employee_workspace_employees"
    ),
    ("approval", "expense_claim_id", "expense_claim", "expense_claim_id"): (
        "fk_approvals_expense_claim_workspace_expense_claims"
    ),
    ("approval", "approver_employee_id", "employee", "employee_id"): (
        "fk_approvals_approver_workspace_employees"
    ),
    ("client_ticket", "client_id", "client", "client_id"): (
        "fk_client_tickets_client_workspace_clients"
    ),
    ("client_ticket", "assignee_employee_id", "employee", "employee_id"): (
        "fk_client_tickets_assignee_workspace_employees"
    ),
    ("meeting", "client_id", "client", "client_id"): "fk_meetings_client_workspace_clients",
    ("meeting", "organizer_employee_id", "employee", "employee_id"): (
        "fk_meetings_organizer_workspace_employees"
    ),
    ("feedback", "client_id", "client", "client_id"): "fk_feedback_client_workspace_clients",
    ("invoice", "client_id", "client", "client_id"): "fk_invoices_client_workspace_clients",
    ("payment", "invoice_id", "invoice", "invoice_id"): "fk_payments_invoice_workspace_invoices",
}

_Identity = tuple[str, str, str, str]


@dataclass(frozen=True)
class _ProfileHit:
    left_column: str
    right_column: str
    right_sheet: str
    overlap_count: int
    left_coverage: float
    right_coverage: float
    kind: str


@dataclass(frozen=True)
class _Proposal:
    """One direct foreign key this pass wants stored. Never N:M or 1:1."""

    identity: _Identity
    dangling: RelationshipDangling
    certain: bool
    origin: RelationshipDefinitionOrigin
    evidence: dict


def detect_relationships(session: Session, workspace_id: UUID, job_id: UUID) -> DetectionResult:
    """Merge one detection pass into the current mapping revision.

    The caller owns the transaction. Rows are flushed and not committed.
    Sample distinct ratios are not read and cannot choose cardinality.
    """

    session.flush()
    session.scalar(select(ImportJob.id).where(ImportJob.id == job_id).with_for_update())
    job = _load_job(session, job_id)
    _require_detectable(job, workspace_id)
    assert job is not None
    registry = get_registry()
    proposals = _proposals(session, job, registry)
    detection = _upsert_detection(session, job)
    _merge(session, job, detection, proposals)
    session.flush()
    return DetectionResult(
        job_id=job.id,
        workspace_id=job.workspace_id,
        mapping_revision=job.mapping_revision,
        detection_id=detection.id,
    )


def _load_job(session: Session, job_id: UUID) -> ImportJob | None:
    return session.scalars(
        select(ImportJob)
        .where(ImportJob.id == job_id)
        .options(
            selectinload(ImportJob.mapping_profile).selectinload(MappingProfile.schema_version),
        )
    ).one_or_none()


def _require_detectable(job: ImportJob | None, workspace_id: UUID) -> None:
    if job is None or job.workspace_id != workspace_id:
        raise RelationshipDetectionError("import_not_found", "Import job does not exist.", 404)
    status = _text(job.status)
    if status in {ImportJobStatus.COMMITTING.value, ImportJobStatus.COMMITTED.value}:
        raise RelationshipDetectionError("mapping_locked", "This import can no longer be changed.")
    profile = job.mapping_profile
    if status != ImportJobStatus.CONFIRMED.value or job.mapping_revision < 1 or profile is None:
        raise RelationshipDetectionError(
            "mapping_not_confirmed",
            "Confirm the import before detecting relationships.",
        )
    if profile.workspace_id != workspace_id or profile.schema_version is None:
        raise RelationshipDetectionError(
            "mapping_not_confirmed",
            "Confirm the import before detecting relationships.",
        )
    if profile.schema_version.version != SCHEMA_VERSION:
        raise RelationshipDetectionError(
            "schema_version_mismatch",
            "The confirmed profile is pinned to a different registry version.",
        )


def _proposals(session: Session, job: ImportJob, registry: Registry) -> list[_Proposal]:
    sheets = _sheets(session, job)
    classified = {
        sheet.name: sheet.classified_entity
        for sheet in sheets
        if sheet.classified_entity
    }
    mapped = _mapped_fields(session, job, classified)
    overlaps = _overlaps(session, sheets, classified, registry)
    ambiguous = {key for key, refs in overlaps.items() if len(refs) > 1}
    proposals: dict[_Identity, _Proposal] = {}
    _add_registry_proposals(proposals, registry, mapped, overlaps, ambiguous)
    _add_profile_proposals(proposals, registry, overlaps, ambiguous)
    return list(proposals.values())


def _sheets(session: Session, job: ImportJob) -> list[DatasetSheet]:
    dataset_id = session.scalar(
        select(UploadedDataset.id).where(UploadedDataset.job_id == job.id)
    )
    if dataset_id is None:
        return []
    return list(
        session.scalars(select(DatasetSheet).where(DatasetSheet.dataset_id == dataset_id)).all()
    )


def _mapped_fields(
    session: Session,
    job: ImportJob,
    classified: dict[str, str],
) -> dict[tuple[str, str], list[str]]:
    """Map ``(entity, canonical field)`` to the source columns that map it.

    A sheet with no classification contributes nothing, even when a mapping
    row names a canonical entity.
    """

    profile = job.mapping_profile
    if profile is None:
        return {}
    rows = session.scalars(select(FieldMapping).where(FieldMapping.profile_id == profile.id)).all()
    mapped: dict[tuple[str, str], list[str]] = {}
    for mapping in rows:
        if _text(mapping.disposition) != FieldDisposition.MAP.value:
            continue
        entity = classified.get(mapping.sheet_name)
        field_name = mapping.canonical_field
        if entity is None or entity != mapping.canonical_entity or not field_name:
            continue
        mapped.setdefault((entity, field_name), []).append(mapping.source_field)
    return mapped


def _overlaps(
    session: Session,
    sheets: list[DatasetSheet],
    classified: dict[str, str],
    registry: Registry,
) -> dict[tuple[str, str], dict[str, _ProfileHit]]:
    """Best overlap per ``(entity, source column, ref field)``.

    Unassigned sheets are absent from ``classified`` and produce no hits.
    An overlap that does not name a primary identifier, or that names one
    the classified entity does not reference, is dropped.
    """

    if not sheets:
        return {}
    names = {sheet.id: sheet.name for sheet in sheets}
    sheet_ids = list(names)
    candidates = session.scalars(
        select(ColumnRelationshipCandidate).where(
            ColumnRelationshipCandidate.left_sheet_id.in_(sheet_ids)
        )
    ).all()
    grouped: dict[tuple[str, str], dict[str, _ProfileHit]] = {}
    sheet_entity = {sheet.id: classified.get(sheet.name) for sheet in sheets}
    for candidate in candidates:
        if _text(candidate.kind) != CandidateKind.IDENTIFIER_REFERENCE.value:
            continue
        entity_key = sheet_entity.get(candidate.left_sheet_id)
        if not entity_key:
            continue
        try:
            entity = registry.entity_for(entity_key)
        except KeyError:
            continue
        refs = _refs_for_column(entity, candidate.right_column, registry)
        if not refs:
            continue
        right_sheet = names.get(candidate.right_sheet_id)
        if right_sheet is None:
            continue
        hit = _ProfileHit(
            left_column=candidate.left_column,
            right_column=candidate.right_column,
            right_sheet=right_sheet,
            overlap_count=candidate.overlap_count,
            left_coverage=candidate.left_coverage,
            right_coverage=candidate.right_coverage,
            kind=CandidateKind.IDENTIFIER_REFERENCE.value,
        )
        column_key = (entity_key, candidate.left_column)
        by_field = grouped.setdefault(column_key, {})
        for ref in refs:
            current = by_field.get(ref.name)
            if current is None or _hit_rank(hit) > _hit_rank(current):
                by_field[ref.name] = hit
    return grouped


def _refs_for_column(
    entity: CanonicalEntity,
    right_column: str,
    registry: Registry,
) -> list[CanonicalField]:
    targets = _primary_entities(right_column, registry)
    if not targets:
        return []
    return [
        field
        for field in entity.fields
        if field.data_type == FieldType.REF and field.ref_target in targets
    ]


def _primary_entities(column_name: str, registry: Registry) -> set[str]:
    normalized = normalize_name(column_name)
    found: set[str] = set()
    for entity in registry.entities:
        primary = entity.primary_field()
        labels = {normalize_name(primary.name)}
        labels.update(normalize_name(item) for item in primary.synonyms)
        if normalized in labels:
            found.add(entity.key)
    return found


def _hit_rank(hit: _ProfileHit) -> tuple[int, float]:
    return (hit.overlap_count, hit.left_coverage)


def _add_registry_proposals(
    proposals: dict[_Identity, _Proposal],
    registry: Registry,
    mapped: dict[tuple[str, str], list[str]],
    overlaps: dict[tuple[str, str], dict[str, _ProfileHit]],
    ambiguous: set[tuple[str, str]],
) -> None:
    for (entity_key, field_name), sources in mapped.items():
        if any((entity_key, source) in ambiguous for source in sources):
            # The mapped column is an equally legal ref for more than one
            # relationship. The profile pass emits the suggestions.
            continue
        try:
            entity = registry.entity_for(entity_key)
            field = entity.field_for(field_name)
        except KeyError:
            continue
        if field.data_type != FieldType.REF or not field.ref_target:
            continue
        relationship = _relationship(entity, field_name)
        if relationship is None:
            continue
        if relationship.cardinality.value != RelationshipCardinality.MANY_TO_ONE.value:
            continue
        try:
            target = registry.entity_for(relationship.target_entity)
            primary = target.primary_field()
        except KeyError:
            continue
        identity = (entity_key, field_name, target.key, primary.name)
        agrees = (
            relationship.target_entity == field.ref_target
            and not _operational_disagrees(identity)
        )
        profile = _supporting_profile(entity_key, field_name, sources, overlaps, ambiguous)
        reasons = [f"Registry relationship {entity_key}.{field_name} targets {target.key}."]
        if profile is not None:
            reasons.append(_overlap_reason(profile))
        proposals[identity] = _Proposal(
            identity=identity,
            dangling=_dangling(entity, field),
            certain=agrees,
            origin=RelationshipDefinitionOrigin.REGISTRY,
            evidence=_evidence(
                identity,
                registry_match=True,
                profile=profile,
                reasons=reasons,
            ),
        )


def _supporting_profile(
    entity_key: str,
    field_name: str,
    sources: list[str],
    overlaps: dict[tuple[str, str], dict[str, _ProfileHit]],
    ambiguous: set[tuple[str, str]],
) -> _ProfileHit | None:
    """Unique overlap on a mapped source column for this same ref."""

    best: _ProfileHit | None = None
    for source in sources:
        column_key = (entity_key, source)
        if column_key in ambiguous:
            continue
        hit = overlaps.get(column_key, {}).get(field_name)
        if hit is None:
            continue
        if best is None or _hit_rank(hit) > _hit_rank(best):
            best = hit
    return best


def _add_profile_proposals(
    proposals: dict[_Identity, _Proposal],
    registry: Registry,
    overlaps: dict[tuple[str, str], dict[str, _ProfileHit]],
    ambiguous: set[tuple[str, str]],
) -> None:
    for column_key, by_field in overlaps.items():
        entity_key = column_key[0]
        multi = column_key in ambiguous
        try:
            entity = registry.entity_for(entity_key)
        except KeyError:
            continue
        for field_name, hit in by_field.items():
            try:
                field = entity.field_for(field_name)
            except KeyError:
                continue
            if field.data_type != FieldType.REF or not field.ref_target:
                continue
            try:
                target = registry.entity_for(field.ref_target)
                primary = target.primary_field()
            except KeyError:
                continue
            identity = (entity_key, field_name, target.key, primary.name)
            existing = proposals.get(identity)
            if existing is not None and existing.certain:
                continue
            if existing is not None and not multi:
                continue
            relationship = _relationship(entity, field_name)
            reason = (
                "overlap matches more than one reference; review required"
                if multi
                else f"the overlapping column matches the {target.key} identifier"
            )
            proposals[identity] = _Proposal(
                identity=identity,
                dangling=_dangling(entity, field),
                certain=False,
                origin=RelationshipDefinitionOrigin.PROFILE,
                evidence=_evidence(
                    identity,
                    registry_match=relationship is not None
                    and relationship.target_entity == field.ref_target,
                    profile=hit,
                    reasons=[_overlap_reason(hit), reason],
                ),
            )


def _relationship(entity: CanonicalEntity, field_name: str) -> Relationship | None:
    for relationship in entity.relationships:
        if relationship.field == field_name:
            return relationship
    return None


def _dangling(entity: CanonicalEntity, field: CanonicalField) -> RelationshipDangling:
    relationship = _relationship(entity, field.name)
    if relationship is not None:
        return RelationshipDangling(relationship.dangling.value)
    if field.required:
        return RelationshipDangling.ERROR
    return RelationshipDangling.WARNING


def _operational_disagrees(identity: _Identity) -> bool:
    entity, field, referenced_entity, referenced_field = identity
    for key in _OPERATIONAL_FOREIGN_KEYS:
        if (
            key[0] == entity
            and key[1] == field
            and key[2:] != (referenced_entity, referenced_field)
        ):
            return True
    return False


def _evidence(
    identity: _Identity,
    *,
    registry_match: bool,
    profile: _ProfileHit | None,
    reasons: list[str],
) -> dict:
    return {
        "registry_match": registry_match,
        "foreign_key": _OPERATIONAL_FOREIGN_KEYS.get(identity),
        "unique_constraint": None,
        "profile": None if profile is None else _profile_document(profile),
        "reasons": list(reasons),
    }


def _profile_document(hit: _ProfileHit) -> dict:
    return {
        "left_column": hit.left_column,
        "right_column": hit.right_column,
        "right_sheet": hit.right_sheet,
        "overlap_count": hit.overlap_count,
        "left_coverage": hit.left_coverage,
        "right_coverage": hit.right_coverage,
        "kind": hit.kind,
    }


def _overlap_reason(hit: _ProfileHit) -> str:
    return (
        f"value overlap with {hit.right_column} "
        f"(left coverage {hit.left_coverage:.2f})"
    )


def _upsert_detection(session: Session, job: ImportJob) -> ImportRelationshipDetection:
    detection = session.scalar(
        select(ImportRelationshipDetection).where(
            ImportRelationshipDetection.job_id == job.id,
            ImportRelationshipDetection.workspace_id == job.workspace_id,
            ImportRelationshipDetection.mapping_revision == job.mapping_revision,
        )
    )
    if detection is not None:
        return detection
    detection = ImportRelationshipDetection(
        job_id=job.id,
        workspace_id=job.workspace_id,
        mapping_revision=job.mapping_revision,
    )
    session.add(detection)
    session.flush()
    return detection


def _merge(
    session: Session,
    job: ImportJob,
    detection: ImportRelationshipDetection,
    proposals: list[_Proposal],
) -> None:
    existing = list(
        session.scalars(
            select(ImportRelationshipDefinition).where(
                ImportRelationshipDefinition.job_id == job.id,
                ImportRelationshipDefinition.workspace_id == job.workspace_id,
                ImportRelationshipDefinition.mapping_revision == job.mapping_revision,
            )
        ).all()
    )
    by_identity = {
        key: row for row in existing if (key := _identity(row)) is not None
    }
    by_id = {row.id: row for row in existing}
    matched: set[UUID] = set()
    for proposal in proposals:
        row = by_identity.get(proposal.identity)
        if row is None:
            row = _insert_direct(session, job, detection, proposal)
            by_identity[proposal.identity] = row
            by_id[row.id] = row
        else:
            _apply_existing(row, proposal, by_id)
        matched.add(row.id)

    missing_legs: list[ImportRelationshipDefinition] = []
    for row in existing:
        if row.id in matched:
            continue
        if _is(row.role, RelationshipDefinitionRole.MANY_TO_MANY):
            continue
        if _is(row.role, RelationshipDefinitionRole.JUNCTION_FK):
            missing_legs.append(row)
            continue
        if _is(row.origin, RelationshipDefinitionOrigin.USER):
            continue
        if row.user_modified or _is(row.status, RelationshipDefinitionStatus.REJECTED):
            continue
        if _is(row.status, RelationshipDefinitionStatus.APPROVED):
            continue
        if _stale_automatic_direct(row):
            session.delete(row)
    for leg in missing_legs:
        _mark_missing_leg(leg, by_id)


def _apply_existing(
    row: ImportRelationshipDefinition,
    proposal: _Proposal,
    by_id: dict[UUID, ImportRelationshipDefinition],
) -> None:
    """Apply the first merge rule that fits. Detect does not approve."""

    if _is(row.role, RelationshipDefinitionRole.JUNCTION_FK):
        _refresh_attached_leg(row, proposal, by_id)
        return
    if _is(row.role, RelationshipDefinitionRole.MANY_TO_MANY):
        return
    if not _is(row.role, RelationshipDefinitionRole.DIRECT):
        return
    # Evidence only. Status, origin, cardinality, direction, and validation
    # stay. Origin is immutable, and a trusted row must have origin=registry,
    # so neither a user suggestion nor an automatic profile suggestion is
    # promoted when a later pass is certain.
    row.evidence = _copy_evidence(proposal.evidence)


def _refresh_attached_leg(
    row: ImportRelationshipDefinition,
    proposal: _Proposal,
    by_id: dict[UUID, ImportRelationshipDefinition],
) -> None:
    """Replace evidence. Leave ownership, status, and the user's orientation.

    A restored field clears only the detection issue that said it was gone.
    A leg whose foreign key is on the wrong entity is left attached and is
    not described as a missing field.
    """

    parent = by_id.get(row.parent_definition_id) if row.parent_definition_id else None
    row.evidence = _copy_evidence(proposal.evidence)
    if not _leg_belongs_to_junction(parent, row):
        return
    issue = _junction_field_missing(row)
    _drop_detection_issue(row, issue)
    if parent is not None:
        _drop_detection_issue(parent, issue)


def _leg_belongs_to_junction(
    parent: ImportRelationshipDefinition | None,
    leg: ImportRelationshipDefinition,
) -> bool:
    return (
        parent is not None
        and _is(parent.role, RelationshipDefinitionRole.MANY_TO_MANY)
        and parent.junction_entity == leg.fk_entity
    )


def _mark_missing_leg(
    leg: ImportRelationshipDefinition,
    by_id: dict[UUID, ImportRelationshipDefinition],
) -> None:
    """Keep the attachment. The parent and the leg become invalid."""

    issue = _junction_field_missing(leg)
    _gain_issue(leg, issue)
    parent = by_id.get(leg.parent_definition_id) if leg.parent_definition_id else None
    if parent is not None:
        _gain_issue(parent, issue)


def _stale_automatic_direct(row: ImportRelationshipDefinition) -> bool:
    if not _is(row.role, RelationshipDefinitionRole.DIRECT) or row.user_modified:
        return False
    if _text(row.origin) not in {
        RelationshipDefinitionOrigin.REGISTRY.value,
        RelationshipDefinitionOrigin.PROFILE.value,
    }:
        return False
    return _text(row.status) in {
        RelationshipDefinitionStatus.SUGGESTED.value,
        RelationshipDefinitionStatus.TRUSTED.value,
    }


def _insert_direct(
    session: Session,
    job: ImportJob,
    detection: ImportRelationshipDetection,
    proposal: _Proposal,
) -> ImportRelationshipDefinition:
    fk_entity, fk_field, referenced_entity, referenced_field = proposal.identity
    certain = proposal.certain and proposal.origin == RelationshipDefinitionOrigin.REGISTRY
    row = ImportRelationshipDefinition(
        job_id=job.id,
        workspace_id=job.workspace_id,
        mapping_revision=detection.mapping_revision,
        role=RelationshipDefinitionRole.DIRECT,
        source_entity=fk_entity,
        source_field=fk_field,
        target_entity=referenced_entity,
        target_field=referenced_field,
        cardinality=RelationshipCardinality.MANY_TO_ONE,
        fk_entity=fk_entity,
        fk_field=fk_field,
        referenced_entity=referenced_entity,
        referenced_field=referenced_field,
        dangling=proposal.dangling,
        status=(
            RelationshipDefinitionStatus.TRUSTED
            if certain
            else RelationshipDefinitionStatus.SUGGESTED
        ),
        origin=proposal.origin if not certain else RelationshipDefinitionOrigin.REGISTRY,
        review_required=not certain,
        user_modified=False,
        confirmed_by=RelationshipConfirmation.SYSTEM if certain else None,
        junction_entity=None,
        parent_definition_id=None,
        prior_direct=None,
        evidence=_copy_evidence(proposal.evidence),
        validation=_valid_validation(),
    )
    session.add(row)
    session.flush()
    return row


def _identity(row: ImportRelationshipDefinition) -> _Identity | None:
    if row.fk_entity is None or row.fk_field is None:
        return None
    if row.referenced_entity is None or row.referenced_field is None:
        return None
    return (row.fk_entity, row.fk_field, row.referenced_entity, row.referenced_field)


def _copy_evidence(evidence: dict) -> dict:
    profile = evidence.get("profile")
    return {
        "registry_match": bool(evidence.get("registry_match")),
        "foreign_key": evidence.get("foreign_key"),
        "unique_constraint": evidence.get("unique_constraint"),
        "profile": None if profile is None else dict(profile),
        "reasons": list(evidence.get("reasons") or []),
    }


def _valid_validation() -> dict:
    return {"valid": True, "issues": []}


def _junction_field_missing(leg: ImportRelationshipDefinition) -> dict[str, str]:
    return {
        "code": "junction_field_missing",
        "severity": "error",
        "message": (
            f"Mapped field {leg.fk_entity}.{leg.fk_field} is gone, "
            "so this junction leg is no longer available."
        ),
    }


def _drop_detection_issue(row: ImportRelationshipDefinition, issue: dict[str, str]) -> None:
    """Remove one detection issue. Leave every other issue in place."""

    current = row.validation if isinstance(row.validation, dict) else None
    if not isinstance(current, dict):
        return
    issues = [dict(item) for item in current.get("issues") or []]
    kept = [
        item
        for item in issues
        if item.get("code") != issue["code"] or item.get("message") != issue["message"]
    ]
    if len(kept) == len(issues):
        return
    row.validation = {"valid": not kept, "issues": kept}


def _gain_issue(row: ImportRelationshipDefinition, issue: dict[str, str]) -> None:
    current = row.validation if isinstance(row.validation, dict) else {}
    issues = [dict(item) for item in current.get("issues") or []]
    if not any(
        item.get("code") == issue["code"] and item.get("message") == issue["message"]
        for item in issues
    ):
        issues.append(dict(issue))
    row.validation = {"valid": False, "issues": issues}


def _text(value: object) -> str:
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _is(value: object, expected: Enum) -> bool:
    return _text(value) == expected.value


# --- Definition HTTP API. The caller owns the transaction. ---


class RelationshipDefinitionError(Exception):
    """A definition read or write cannot finish. A write leaves the transaction uncommitted."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


@dataclass(frozen=True)
class DefinitionDocument:
    """One stored arrow plus the leg ids derived for an N:M parent."""

    row: ImportRelationshipDefinition
    leg_definition_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class DefinitionListDocument:
    job_id: UUID
    mapping_revision: int
    schema_version: str
    entity_order: tuple[str, ...]
    detected: bool
    definitions: tuple[DefinitionDocument, ...]


@dataclass(frozen=True)
class DefinitionWrite:
    """Fields the client may send. ``present`` is the set of keys that were included."""

    mapping_revision: int | None = None
    source_entity: str | None = None
    source_field: str | None = None
    target_entity: str | None = None
    target_field: str | None = None
    cardinality: str | None = None
    status: str | None = None
    junction_entity: str | None = None
    present: frozenset[str] = frozenset()


@dataclass(frozen=True)
class DeleteOutcome:
    """``document`` is set when the row was rejected instead of removed."""

    deleted: bool
    document: DefinitionDocument | None = None


_EDITABLE = frozenset(
    {
        "source_entity",
        "source_field",
        "target_entity",
        "target_field",
        "cardinality",
        "status",
        "junction_entity",
    }
)
_DIRECT_CARDINALITIES = frozenset(
    {
        RelationshipCardinality.ONE_TO_ONE.value,
        RelationshipCardinality.MANY_TO_ONE.value,
        RelationshipCardinality.ONE_TO_MANY.value,
    }
)
_TABLE_ENTITIES = {
    "employees": "employee",
    "hr_requests": "hr_request",
    "vendors": "vendor",
    "vendor_tickets": "vendor_ticket",
    "expense_claims": "expense_claim",
    "approvals": "approval",
    "clients": "client",
    "client_tickets": "client_ticket",
    "meetings": "meeting",
    "feedback": "feedback",
    "invoices": "invoice",
    "payments": "payment",
}


def list_relationship_definitions(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    *,
    status: str | None = None,
) -> DefinitionListDocument:
    """Return stored rows. This never detects and never inserts."""

    job = _job_in_workspace(session, workspace_id, job_id)
    status_filter = _status_filter(status)
    return _list_document(session, job, status_filter)


def detect_relationship_definitions(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    *,
    mapping_revision: int | None = None,
) -> DefinitionListDocument:
    """Run one detection pass and drop the resolution only when a material field changed."""

    job = _writable_job(session, workspace_id, job_id, mapping_revision)
    before = _material_signature(session, job)
    detect_relationships(session, workspace_id, job_id)
    _drop_resolution_if_changed(session, job, before)
    return _list_document(session, job, None)


def create_relationship_definition(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    write: DefinitionWrite,
) -> DefinitionDocument:
    """Save a direct relationship or an N:M parent. Save does not approve."""

    job = _writable_job(session, workspace_id, job_id, write.mapping_revision)
    _require_detection(session, job)
    shape = _shape_from_create(write)
    before = _material_signature(session, job)
    if shape.cardinality == RelationshipCardinality.MANY_TO_MANY:
        row = _create_many_to_many(session, job, shape)
    else:
        row = _create_direct(session, job, shape)
    _commit_definition_edit(session, job, before)
    return _document_for(session, job, row)


def update_relationship_definition(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    definition_id: UUID,
    write: DefinitionWrite,
) -> DefinitionDocument:
    """Save, approve, or reject one definition. A junction leg is not editable."""

    job = _writable_job(session, workspace_id, job_id, write.mapping_revision)
    row = _definition_in_job(session, job, definition_id)
    if not (write.present & _EDITABLE):
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "Choose a field or a status to change.",
        )
    if _is(row.role, RelationshipDefinitionRole.JUNCTION_FK):
        raise RelationshipDefinitionError(
            "relationship_managed_by_parent",
            f"This foreign key is managed by relationship {row.parent_definition_id}.",
        )
    before = _material_signature(session, job)
    if _is(row.role, RelationshipDefinitionRole.MANY_TO_MANY):
        _update_many_to_many(session, job, row, write)
    else:
        _update_direct(session, job, row, write)
    _commit_definition_edit(session, job, before)
    return _document_for(session, job, row)


def delete_relationship_definition(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    definition_id: UUID,
    *,
    mapping_revision: int | None = None,
) -> DeleteOutcome:
    """Reject a registry direct, or remove a user direct or an N:M parent."""

    job = _writable_job(session, workspace_id, job_id, mapping_revision)
    row = _definition_in_job(session, job, definition_id)
    if _is(row.role, RelationshipDefinitionRole.JUNCTION_FK):
        raise RelationshipDefinitionError(
            "relationship_managed_by_parent",
            f"This foreign key is managed by relationship {row.parent_definition_id}.",
        )
    before = _material_signature(session, job)
    if _is(row.role, RelationshipDefinitionRole.MANY_TO_MANY):
        _release_legs(session, job, row)
        row.validation = _valid_validation()
        session.flush()
        session.delete(row)
        session.flush()
        _drop_resolution_if_changed(session, job, before)
        return DeleteOutcome(deleted=True)
    if _text(row.origin) == RelationshipDefinitionOrigin.USER.value and not _registry_would_recreate(row):
        session.delete(row)
        _commit_definition_edit(session, job, before)
        return DeleteOutcome(deleted=True)
    _reject_row(row)
    _commit_definition_edit(session, job, before)
    return DeleteOutcome(deleted=False, document=_document_for(session, job, row))


def validate_relationship_definitions(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    *,
    mapping_revision: int | None = None,
) -> DefinitionListDocument:
    """Recompute validation for the current revision and return the stored rows.

    Detection must already have run. This does not resolve cells, write links,
    or delete the resolution snapshot. Relationship identity, status, origin,
    evidence, and ownership stay as they are.
    """

    job = _writable_job(session, workspace_id, job_id, mapping_revision)
    _require_detection(session, job)
    recompute_relationship_validation(session, job)
    return _list_document(session, job, None)


def recompute_relationship_validation(session: Session, job: ImportJob) -> None:
    """Replace every definition's validation from the current authoritative state.

    The assignment touches ``validation`` only. A resolution snapshot is left
    in place; identity and approval changes drop it through the write path.
    """

    session.flush()
    rows = list(_rows_for_job(session, job))
    documents = _validation_documents(session, job, rows, {})
    for row in rows:
        row.validation = documents[row.id]
    session.flush()


def _commit_definition_edit(
    session: Session,
    job: ImportJob,
    before: frozenset[tuple[object, ...]],
) -> None:
    """Drop the snapshot when the edit changed identity, then recompute validation."""

    session.flush()
    changed = _material_signature(session, job) != before
    if not changed:
        return
    _drop_resolution_if_changed(session, job, before)
    recompute_relationship_validation(session, job)


def _validation_documents(
    session: Session,
    job: ImportJob,
    rows: list[ImportRelationshipDefinition],
    status_overrides: dict[UUID, RelationshipDefinitionStatus],
) -> dict[UUID, dict]:
    classified, mapped = _job_mapping_index(session, job)
    by_id = {row.id: row for row in rows}
    children: dict[UUID, list[ImportRelationshipDefinition]] = {}
    for row in rows:
        if row.parent_definition_id is not None:
            children.setdefault(row.parent_definition_id, []).append(row)
    own = {
        row.id: _own_validation_issues(row, classified, mapped, by_id, status_overrides)
        for row in rows
    }
    documents: dict[UUID, dict] = {}
    for row in rows:
        issues = list(own[row.id])
        status = status_overrides.get(row.id, row.status)
        if _is(row.role, RelationshipDefinitionRole.MANY_TO_MANY) and not _is(
            status, RelationshipDefinitionStatus.REJECTED
        ):
            for leg in children.get(row.id, []):
                issues.extend(own[leg.id])
        documents[row.id] = _validation_from_issues(_dedupe_issues(issues))
    return documents


def _validation_for_row(
    session: Session,
    job: ImportJob,
    row: ImportRelationshipDefinition,
    status: RelationshipDefinitionStatus,
) -> dict:
    rows = list(_rows_for_job(session, job))
    if all(item.id != row.id for item in rows):
        rows.append(row)
    return _validation_documents(session, job, rows, {row.id: status})[row.id]


def _own_validation_issues(
    row: ImportRelationshipDefinition,
    classified: set[str],
    mapped: set[tuple[str, str]],
    by_id: dict[UUID, ImportRelationshipDefinition],
    status_overrides: dict[UUID, RelationshipDefinitionStatus],
) -> list[dict[str, str]]:
    status = status_overrides.get(row.id, row.status)
    if _is(row.role, RelationshipDefinitionRole.MANY_TO_MANY):
        if _is(status, RelationshipDefinitionStatus.REJECTED):
            return []
        return _parent_validation_issues(row, classified, mapped, by_id)
    shape = _shape_from_row(row)
    if _is(status, RelationshipDefinitionStatus.REJECTED):
        return _rejected_direct_issues(shape)
    issues = _direct_structural_issues(shape)
    issues.extend(_mapped_direct_issues(row, shape, mapped))
    if _is(row.role, RelationshipDefinitionRole.JUNCTION_FK):
        issues.extend(_junction_leg_issues(row, mapped, by_id))
    return issues


def _shape_from_row(row: ImportRelationshipDefinition):
    return _Shape(
        source_entity=row.source_entity,
        source_field=row.source_field,
        target_entity=row.target_entity,
        target_field=row.target_field,
        cardinality=RelationshipCardinality(_text(row.cardinality)),
        junction_entity=row.junction_entity,
    )


def _direct_structural_issues(shape) -> list[dict[str, str]]:
    """Structural direct-arrow problems, in the same order as the write-time 400s."""

    registry = get_registry()
    issues: list[dict[str, str]] = []
    for label, entity_key, field_name in (
        ("Source", shape.source_entity, shape.source_field),
        ("Target", shape.target_entity, shape.target_field),
    ):
        if not entity_key or not str(entity_key).strip():
            issues.append(_issue("invalid_relationship", f"{label} entity is required."))
            return issues
        try:
            registry.entity_for(entity_key)
        except KeyError:
            issues.append(_issue("invalid_relationship", f"Unknown entity {entity_key}."))
            return issues
        try:
            registry.entity_for(entity_key).field_for(field_name)
        except KeyError:
            issues.append(_issue("invalid_relationship", f"Unknown field {entity_key}.{field_name}."))
            return issues
    stated_ok = _arrangement_ok(registry, *_fk_and_referenced(shape))
    opposite_ok = _arrangement_ok(registry, *_fk_and_referenced(_opposite_cardinality(shape)))
    if not stated_ok and opposite_ok:
        issues.append(
            _issue(
                "cardinality_direction_mismatch",
                (
                    f"Cardinality {shape.cardinality.value} does not place the reference "
                    f"on the foreign-key side of {shape.source_entity}.{shape.source_field}."
                ),
            )
        )
    fk_entity, fk_field, referenced_entity, referenced_field = _fk_and_referenced(shape)
    if not _is_reference_target(registry, referenced_entity, referenced_field):
        issues.append(
            _issue(
                "target_field_not_reference_key",
                f"{referenced_entity}.{referenced_field} is not a reference key.",
            )
        )
    if not _is_foreign_key(registry, fk_entity, fk_field, referenced_entity):
        issues.append(
            _issue(
                "foreign_key_field_unavailable",
                f"{fk_entity}.{fk_field} is not a reference to {referenced_entity}.",
            )
        )
    if shape.cardinality == RelationshipCardinality.ONE_TO_ONE and not _field_is_unique(
        registry, fk_entity, fk_field
    ):
        issues.append(
            _issue(
                "cardinality_uniqueness_missing",
                f"{fk_entity}.{fk_field} has no explicit uniqueness guarantee.",
            )
        )
    return issues


def _mapped_direct_issues(
    row: ImportRelationshipDefinition,
    shape,
    mapped: set[tuple[str, str]],
) -> list[dict[str, str]]:
    """A direct ref that the confirmed mapping does not include cannot be approved.

    Junction legs use ``junction_field_missing`` for that same absence.
    ``foreign_key_field_unavailable`` is the spec's code for an FK side that
    is not an available reference. Sample profiles are not consulted.
    """

    if _is(row.role, RelationshipDefinitionRole.JUNCTION_FK):
        return []
    fk_entity, fk_field, referenced_entity, _referenced_field = _fk_and_referenced(shape)
    if not _is_foreign_key(get_registry(), fk_entity, fk_field, referenced_entity):
        return []
    if (fk_entity, fk_field) in mapped:
        return []
    return [
        _issue(
            "foreign_key_field_unavailable",
            f"{fk_entity}.{fk_field} is not mapped in this import.",
        )
    ]


def _rejected_direct_issues(shape) -> list[dict[str, str]]:
    identity = _fk_and_referenced(shape)
    if not _fk_field_required(identity):
        return []
    return [
        _issue(
            "required_relationship_rejected",
            f"{identity[0]}.{identity[1]} is required and was rejected.",
        )
    ]


def _parent_validation_issues(
    row: ImportRelationshipDefinition,
    classified: set[str],
    mapped: set[tuple[str, str]],
    by_id: dict[UUID, ImportRelationshipDefinition],
) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    junction_name = row.junction_entity or ""
    if not junction_name.strip():
        return [_issue("junction_entity_missing", "A many-to-many relationship needs a junction entity.")]
    registry = get_registry()
    try:
        junction = registry.entity_for(junction_name)
    except KeyError:
        return [_issue("invalid_relationship", f"Unknown entity {junction_name}.")]
    if not _is_reference_target(registry, row.source_entity, row.source_field):
        issues.append(
            _issue(
                "target_field_not_reference_key",
                f"{row.source_entity}.{row.source_field} is not a reference key.",
            )
        )
    if not _is_reference_target(registry, row.target_entity, row.target_field):
        issues.append(
            _issue(
                "target_field_not_reference_key",
                f"{row.target_entity}.{row.target_field} is not a reference key.",
            )
        )
    if junction.key not in classified:
        issues.append(
            _issue(
                "junction_unassigned",
                f"{junction.key} is not a classified sheet in this import.",
            )
        )
    else:
        primary = junction.primary_field()
        if (junction.key, primary.name) not in mapped:
            issues.append(
                _issue(
                    "junction_field_missing",
                    f"Junction {junction.key} has no mapped primary identifier.",
                )
            )
        source_ref = _one_mapped_ref(junction, row.source_entity, mapped)
        target_ref = _one_mapped_ref(junction, row.target_entity, mapped)
        if source_ref is None or target_ref is None or source_ref.name == target_ref.name:
            issues.append(
                _issue(
                    "junction_field_missing",
                    f"Junction {junction.key} has no mapped reference to one or both ends.",
                )
            )
    attached = [
        candidate
        for candidate in by_id.values()
        if candidate.parent_definition_id == row.id and _is(candidate.role, RelationshipDefinitionRole.JUNCTION_FK)
    ]
    if len(attached) < 2:
        issues.append(
            _issue(
                "junction_field_missing",
                f"Junction {junction_name} is missing an adopted relationship leg.",
            )
        )
    for leg in attached:
        if leg.fk_entity != row.junction_entity:
            issues.append(
                _issue(
                    "invalid_relationship",
                    (
                        f"{leg.fk_entity}.{leg.fk_field} is not a foreign key of "
                        f"junction {row.junction_entity}."
                    ),
                )
            )
    return issues


def _junction_leg_issues(
    row: ImportRelationshipDefinition,
    mapped: set[tuple[str, str]],
    by_id: dict[UUID, ImportRelationshipDefinition],
) -> list[dict[str, str]]:
    parent = by_id.get(row.parent_definition_id) if row.parent_definition_id else None
    issues: list[dict[str, str]] = []
    if parent is None or not _is(parent.role, RelationshipDefinitionRole.MANY_TO_MANY):
        issues.append(
            _issue(
                "invalid_relationship",
                "This junction leg is not attached to a many-to-many relationship.",
            )
        )
    elif parent.junction_entity != row.fk_entity:
        issues.append(
            _issue(
                "invalid_relationship",
                (
                    f"{row.fk_entity}.{row.fk_field} is not a foreign key of "
                    f"junction {parent.junction_entity}."
                ),
            )
        )
    elif row.fk_entity is not None and row.fk_field is not None and (row.fk_entity, row.fk_field) not in mapped:
        issues.append(_junction_field_missing(row))
    return issues


def _validation_from_issues(issues: list[dict[str, str]]) -> dict:
    return {"valid": not issues, "issues": issues}


def _dedupe_issues(issues: list[dict[str, str]]) -> list[dict[str, str]]:
    kept: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in issues:
        key = (item.get("code", ""), item.get("message", ""))
        if key in seen:
            continue
        seen.add(key)
        kept.append(dict(item))
    return kept


def _issue(code: str, message: str) -> dict[str, str]:
    return {"code": code, "severity": "error", "message": message}


def _job_in_workspace(session: Session, workspace_id: UUID, job_id: UUID) -> ImportJob:
    job = _load_job(session, job_id)
    if job is None or job.workspace_id != workspace_id:
        raise RelationshipDefinitionError("import_not_found", "Import job does not exist.", 404)
    return job


def _writable_job(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    expected_revision: int | None,
) -> ImportJob:
    session.flush()
    session.scalar(select(ImportJob.id).where(ImportJob.id == job_id).with_for_update())
    job = _job_in_workspace(session, workspace_id, job_id)
    _require_detectable(job, workspace_id)
    if expected_revision is not None and expected_revision != job.mapping_revision:
        raise RelationshipDefinitionError(
            "mapping_revision_conflict",
            "The mapping revision changed before this relationship could be saved.",
            409,
        )
    return job


def _require_detection(session: Session, job: ImportJob) -> ImportRelationshipDetection:
    detection = session.scalar(
        select(ImportRelationshipDetection).where(
            ImportRelationshipDetection.job_id == job.id,
            ImportRelationshipDetection.workspace_id == job.workspace_id,
            ImportRelationshipDetection.mapping_revision == job.mapping_revision,
        )
    )
    if detection is None:
        raise RelationshipDefinitionError(
            "relationships_not_detected",
            "Detect relationships before changing this configuration.",
            409,
        )
    return detection


def _definition_in_job(
    session: Session,
    job: ImportJob,
    definition_id: UUID,
) -> ImportRelationshipDefinition:
    row = session.scalar(
        select(ImportRelationshipDefinition).where(
            ImportRelationshipDefinition.id == definition_id,
            ImportRelationshipDefinition.job_id == job.id,
            ImportRelationshipDefinition.workspace_id == job.workspace_id,
            ImportRelationshipDefinition.mapping_revision == job.mapping_revision,
        )
    )
    if row is None:
        raise RelationshipDefinitionError(
            "relationship_not_found",
            "Relationship definition does not exist.",
            404,
        )
    return row


def _status_filter(value: str | None) -> RelationshipDefinitionStatus | None:
    if value is None:
        return None
    try:
        return RelationshipDefinitionStatus(value)
    except ValueError as exc:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "Status must be suggested, trusted, approved, or rejected.",
        ) from exc


def _list_document(
    session: Session,
    job: ImportJob,
    status_filter: RelationshipDefinitionStatus | None,
) -> DefinitionListDocument:
    detection = session.scalar(
        select(ImportRelationshipDetection.id).where(
            ImportRelationshipDetection.job_id == job.id,
            ImportRelationshipDetection.workspace_id == job.workspace_id,
            ImportRelationshipDetection.mapping_revision == job.mapping_revision,
        )
    )
    rows = _rows_for_job(session, job)
    legs: dict[UUID, list[UUID]] = {}
    for row in rows:
        if row.parent_definition_id is not None:
            legs.setdefault(row.parent_definition_id, []).append(row.id)
    visible = rows
    if status_filter is not None:
        visible = tuple(row for row in rows if _is(row.status, status_filter))
    documents = tuple(
        DefinitionDocument(
            row=row,
            leg_definition_ids=tuple(legs.get(row.id, ()))
            if _is(row.role, RelationshipDefinitionRole.MANY_TO_MANY)
            else (),
        )
        for row in visible
    )
    return DefinitionListDocument(
        job_id=job.id,
        mapping_revision=job.mapping_revision,
        schema_version=_job_schema_version(job),
        entity_order=get_registry().keys(),
        detected=detection is not None,
        definitions=documents,
    )


def _document_for(
    session: Session,
    job: ImportJob,
    row: ImportRelationshipDefinition,
) -> DefinitionDocument:
    listed = _list_document(session, job, None)
    for document in listed.definitions:
        if document.row.id == row.id:
            return document
    return DefinitionDocument(row=row, leg_definition_ids=())


def _rows_for_job(session: Session, job: ImportJob) -> tuple[ImportRelationshipDefinition, ...]:
    rows = session.scalars(
        select(ImportRelationshipDefinition)
        .where(
            ImportRelationshipDefinition.job_id == job.id,
            ImportRelationshipDefinition.workspace_id == job.workspace_id,
            ImportRelationshipDefinition.mapping_revision == job.mapping_revision,
        )
        .order_by(ImportRelationshipDefinition.created_at, ImportRelationshipDefinition.id)
    ).all()
    return tuple(rows)


def _job_schema_version(job: ImportJob) -> str:
    profile = job.mapping_profile
    if profile is not None and profile.schema_version is not None:
        return profile.schema_version.version
    return SCHEMA_VERSION


@dataclass(frozen=True)
class _Shape:
    source_entity: str
    source_field: str
    target_entity: str
    target_field: str
    cardinality: RelationshipCardinality
    junction_entity: str | None


def _shape_from_create(write: DefinitionWrite) -> _Shape:
    return _parse_shape(
        write.source_entity,
        write.source_field,
        write.target_entity,
        write.target_field,
        write.cardinality,
        write.junction_entity,
        junction_present=True,
    )


def _parse_shape(
    source_entity: str | None,
    source_field: str | None,
    target_entity: str | None,
    target_field: str | None,
    cardinality: str | None,
    junction_entity: str | None,
    *,
    junction_present: bool,
) -> _Shape:
    source_entity = _required_token(source_entity, "Source entity")
    source_field = _required_token(source_field, "Source field")
    target_entity = _required_token(target_entity, "Target entity")
    target_field = _required_token(target_field, "Target field")
    cardinality_value = _cardinality(cardinality)
    junction = _optional_token(junction_entity) if junction_present or junction_entity else None
    if cardinality_value == RelationshipCardinality.MANY_TO_MANY:
        if junction is None:
            raise RelationshipDefinitionError(
                "junction_entity_missing",
                "A many-to-many relationship needs a junction entity.",
            )
    elif junction is not None:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "A junction entity is only valid when the cardinality is many-to-many.",
        )
    return _Shape(
        source_entity=source_entity,
        source_field=source_field,
        target_entity=target_entity,
        target_field=target_field,
        cardinality=cardinality_value,
        junction_entity=junction,
    )


def _required_token(value: str | None, label: str) -> str:
    if value is None or not str(value).strip():
        raise RelationshipDefinitionError("invalid_relationship", f"{label} is required.")
    return str(value).strip()


def _optional_token(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _cardinality(value: str | None) -> RelationshipCardinality:
    if value is None or not str(value).strip():
        raise RelationshipDefinitionError("invalid_relationship", "Cardinality is required.")
    try:
        return RelationshipCardinality(str(value).strip())
    except ValueError as exc:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "Cardinality is not a known relationship cardinality.",
        ) from exc


def _requested_status(value: str | None) -> RelationshipDefinitionStatus | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    if cleaned in {
        RelationshipDefinitionStatus.TRUSTED.value,
        RelationshipDefinitionStatus.SUGGESTED.value,
    }:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "Status can be set to approved or rejected.",
        )
    if cleaned not in {
        RelationshipDefinitionStatus.APPROVED.value,
        RelationshipDefinitionStatus.REJECTED.value,
    }:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "Status can be set to approved or rejected.",
        )
    return RelationshipDefinitionStatus(cleaned)


def _create_direct(session: Session, job: ImportJob, shape: _Shape) -> ImportRelationshipDefinition:
    _validate_direct_shape(shape)
    identity = _shape_identity(shape)
    existing = _row_for_identity(session, job, identity)
    if existing is None:
        return _insert_user_direct(session, job, shape, identity)
    if _is(existing.role, RelationshipDefinitionRole.JUNCTION_FK):
        _raise_owned(existing)
    if not _is(existing.role, RelationshipDefinitionRole.DIRECT):
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "This foreign key is already stored and cannot be saved as a direct relationship.",
        )
    same = _same_direct_arrow(existing, shape)
    if same and not _is(existing.status, RelationshipDefinitionStatus.REJECTED):
        return existing
    _assign_direct_shape(existing, shape, identity)
    _mark_saved(existing)
    _clear_direct_validation(existing)
    return existing


def _insert_user_direct(
    session: Session,
    job: ImportJob,
    shape: _Shape,
    identity: _Identity,
) -> ImportRelationshipDefinition:
    registry_match = _registry_would_recreate_identity(identity)
    reasons = [f"Saved by the user as {shape.source_entity}.{shape.source_field}."]
    if registry_match:
        reasons.insert(
            0,
            f"Registry relationship {identity[0]}.{identity[1]} targets {identity[2]}.",
        )
    row = ImportRelationshipDefinition(
        job_id=job.id,
        workspace_id=job.workspace_id,
        mapping_revision=job.mapping_revision,
        role=RelationshipDefinitionRole.DIRECT,
        source_entity=shape.source_entity,
        source_field=shape.source_field,
        target_entity=shape.target_entity,
        target_field=shape.target_field,
        cardinality=shape.cardinality,
        fk_entity=identity[0],
        fk_field=identity[1],
        referenced_entity=identity[2],
        referenced_field=identity[3],
        dangling=_dangling_for_identity(identity),
        status=RelationshipDefinitionStatus.SUGGESTED,
        origin=RelationshipDefinitionOrigin.USER,
        review_required=True,
        user_modified=True,
        confirmed_by=None,
        junction_entity=None,
        parent_definition_id=None,
        prior_direct=None,
        evidence=_evidence(identity, registry_match=registry_match, profile=None, reasons=reasons),
        validation=_valid_validation(),
    )
    session.add(row)
    return row


def _create_many_to_many(session: Session, job: ImportJob, shape: _Shape) -> ImportRelationshipDefinition:
    assert shape.junction_entity is not None
    refs = _validate_many_to_many(session, job, shape)
    parent = _matching_parent(session, job, shape)
    if parent is not None and _same_orientation(parent, shape) and not _is(
        parent.status, RelationshipDefinitionStatus.REJECTED
    ):
        return parent
    created = parent is None
    was_rejected = parent is not None and _is(parent.status, RelationshipDefinitionStatus.REJECTED)
    was_approved = parent is not None and _is(parent.status, RelationshipDefinitionStatus.APPROVED)
    orientation_changed = parent is not None and not _same_orientation(parent, shape)
    if created or was_rejected:
        _assert_legs_adoptable(
            session,
            job,
            shape,
            refs,
            parent.id if parent is not None else uuid4(),
        )
    if parent is None:
        parent = _insert_parent(session, job, shape)
    else:
        _assign_parent_orientation(parent, shape)
    if created or was_rejected or not _legs_attached(session, job, parent, refs):
        _adopt_legs(session, job, parent, refs)
    if created or was_rejected:
        _mark_saved(parent)
        parent.origin = RelationshipDefinitionOrigin.USER
        parent.validation = _valid_validation()
    elif orientation_changed and was_approved:
        _mark_saved(parent)
    return parent


def _insert_parent(session: Session, job: ImportJob, shape: _Shape) -> ImportRelationshipDefinition:
    row = ImportRelationshipDefinition(
        job_id=job.id,
        workspace_id=job.workspace_id,
        mapping_revision=job.mapping_revision,
        role=RelationshipDefinitionRole.MANY_TO_MANY,
        source_entity=shape.source_entity,
        source_field=shape.source_field,
        target_entity=shape.target_entity,
        target_field=shape.target_field,
        cardinality=RelationshipCardinality.MANY_TO_MANY,
        fk_entity=None,
        fk_field=None,
        referenced_entity=None,
        referenced_field=None,
        dangling=RelationshipDangling.ERROR,
        status=RelationshipDefinitionStatus.SUGGESTED,
        origin=RelationshipDefinitionOrigin.USER,
        review_required=True,
        user_modified=True,
        confirmed_by=None,
        junction_entity=shape.junction_entity,
        parent_definition_id=None,
        prior_direct=None,
        evidence={
            "registry_match": False,
            "foreign_key": None,
            "unique_constraint": None,
            "profile": None,
            "reasons": [f"Saved many-to-many relationship through {shape.junction_entity}."],
        },
        validation=_valid_validation(),
    )
    session.add(row)
    session.flush()
    return row


def _update_direct(
    session: Session,
    job: ImportJob,
    row: ImportRelationshipDefinition,
    write: DefinitionWrite,
) -> None:
    shape = _merged_direct_shape(row, write)
    if shape.cardinality == RelationshipCardinality.MANY_TO_MANY:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "Changing a direct relationship into many-to-many is not supported.",
        )
    requested = _requested_status(write.status if "status" in write.present else None)
    _validate_direct_shape(shape)
    identity = _shape_identity(shape)
    other = _row_for_identity(session, job, identity)
    if other is not None and other.id != row.id:
        if _is(other.role, RelationshipDefinitionRole.JUNCTION_FK):
            _raise_owned(other)
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "Another relationship already uses this foreign key.",
        )
    field_changed = not _same_direct_arrow(row, shape)
    if field_changed:
        _assign_direct_shape(row, shape, identity)
        _clear_direct_validation(row)
    _apply_status(session, job, row, requested, field_changed)


def _update_many_to_many(
    session: Session,
    job: ImportJob,
    row: ImportRelationshipDefinition,
    write: DefinitionWrite,
) -> None:
    shape = _merged_parent_shape(row, write)
    if shape.cardinality != RelationshipCardinality.MANY_TO_MANY:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "Changing a many-to-many relationship to another cardinality is not supported.",
        )
    requested = _requested_status(write.status if "status" in write.present else None)
    refs = _validate_many_to_many(session, job, shape)
    other = _matching_parent(session, job, shape)
    if other is not None and other.id != row.id:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            "Another many-to-many relationship already uses these ends.",
        )
    field_changed = not _same_orientation(row, shape) or row.junction_entity != shape.junction_entity
    ends_changed = _parent_ends_changed(row, shape)
    if field_changed:
        _assign_parent_orientation(row, shape)
    if ends_changed or row.junction_entity != shape.junction_entity:
        _release_legs(session, job, row)
        _adopt_legs(session, job, row, refs)
    elif _is(row.status, RelationshipDefinitionStatus.REJECTED) and requested == RelationshipDefinitionStatus.APPROVED:
        _adopt_legs(session, job, row, refs)
    elif requested is None and _is(row.status, RelationshipDefinitionStatus.REJECTED):
        _adopt_legs(session, job, row, refs)
    _apply_status(session, job, row, requested, field_changed)


def _merged_direct_shape(row: ImportRelationshipDefinition, write: DefinitionWrite) -> _Shape:
    junction = row.junction_entity
    junction_present = False
    if "junction_entity" in write.present:
        junction = _optional_token(write.junction_entity)
        junction_present = True
    return _parse_shape(
        write.source_entity if "source_entity" in write.present else row.source_entity,
        write.source_field if "source_field" in write.present else row.source_field,
        write.target_entity if "target_entity" in write.present else row.target_entity,
        write.target_field if "target_field" in write.present else row.target_field,
        write.cardinality if "cardinality" in write.present else _text(row.cardinality),
        junction,
        junction_present=junction_present or junction is not None,
    )


def _merged_parent_shape(row: ImportRelationshipDefinition, write: DefinitionWrite) -> _Shape:
    junction = row.junction_entity
    if "junction_entity" in write.present:
        junction = write.junction_entity
    return _parse_shape(
        write.source_entity if "source_entity" in write.present else row.source_entity,
        write.source_field if "source_field" in write.present else row.source_field,
        write.target_entity if "target_entity" in write.present else row.target_entity,
        write.target_field if "target_field" in write.present else row.target_field,
        write.cardinality if "cardinality" in write.present else _text(row.cardinality),
        junction,
        junction_present=True,
    )


def _apply_status(
    session: Session,
    job: ImportJob,
    row: ImportRelationshipDefinition,
    requested: RelationshipDefinitionStatus | None,
    field_changed: bool,
) -> None:
    if requested is None:
        if field_changed:
            _mark_saved(row)
            if _is(row.role, RelationshipDefinitionRole.DIRECT):
                _clear_direct_validation(row)
        return
    if requested == RelationshipDefinitionStatus.APPROVED:
        session.flush()
        fresh = _validation_for_row(session, job, row, RelationshipDefinitionStatus.APPROVED)
        if not fresh["valid"]:
            raise RelationshipDefinitionError(
                "relationship_invalid",
                "This relationship is not valid and cannot be approved.",
            )
        if field_changed:
            row.user_modified = True
        if _is(row.role, RelationshipDefinitionRole.MANY_TO_MANY) and _is(
            row.status, RelationshipDefinitionStatus.REJECTED
        ):
            # Adoption already ran. Keep the parent's validation clear of the retired rejection.
            row.validation = _valid_validation()
        elif field_changed and _is(row.role, RelationshipDefinitionRole.DIRECT):
            _clear_direct_validation(row)
        elif _only_rejection_issue(row.validation):
            row.validation = _valid_validation()
        row.status = RelationshipDefinitionStatus.APPROVED
        row.confirmed_by = RelationshipConfirmation.USER
        row.review_required = False
        return
    _reject_row(row)
    if _is(row.role, RelationshipDefinitionRole.MANY_TO_MANY):
        _release_legs(session, job, row)


def _reject_row(row: ImportRelationshipDefinition) -> None:
    if _is(row.status, RelationshipDefinitionStatus.TRUSTED) or _is(row.role, RelationshipDefinitionRole.DIRECT):
        if _is(row.status, RelationshipDefinitionStatus.TRUSTED):
            row.user_modified = True
        elif _text(row.origin) != RelationshipDefinitionOrigin.USER.value:
            row.user_modified = True
    row.status = RelationshipDefinitionStatus.REJECTED
    row.confirmed_by = RelationshipConfirmation.USER
    row.review_required = False
    row.validation = _rejection_validation(row)


def _mark_saved(row: ImportRelationshipDefinition) -> None:
    row.status = RelationshipDefinitionStatus.SUGGESTED
    row.confirmed_by = None
    row.user_modified = True
    row.review_required = True


def _only_rejection_issue(validation: object) -> bool:
    if not isinstance(validation, dict):
        return False
    issues = list(validation.get("issues") or [])
    return bool(issues) and all(item.get("code") == "required_relationship_rejected" for item in issues)


def _clear_direct_validation(row: ImportRelationshipDefinition) -> None:
    row.validation = _valid_validation()


def _rejection_validation(row: ImportRelationshipDefinition) -> dict:
    if _is(row.role, RelationshipDefinitionRole.MANY_TO_MANY):
        return _valid_validation()
    identity = _identity(row)
    if identity is None or not _fk_field_required(identity):
        return _valid_validation()
    return {
        "valid": False,
        "issues": [
            {
                "code": "required_relationship_rejected",
                "severity": "error",
                "message": (
                    f"{identity[0]}.{identity[1]} is required and was rejected."
                ),
            }
        ],
    }


def _fk_field_required(identity: _Identity) -> bool:
    try:
        field = get_registry().entity_for(identity[0]).field_for(identity[1])
    except KeyError:
        return False
    return bool(field.required)


def _validate_direct_shape(shape: _Shape) -> None:
    issues = _direct_structural_issues(shape)
    if issues:
        first = issues[0]
        raise RelationshipDefinitionError(first["code"], first["message"])


def _opposite_cardinality(shape: _Shape) -> _Shape:
    """Same arrow with the foreign key on the other end.

    ``one_to_many`` places the foreign key on the target. The other three
    direct cardinalities place it on the source. Comparing those two
    arrangements shows whether the requested cardinality points the wrong way.
    """

    opposite = (
        RelationshipCardinality.MANY_TO_ONE
        if shape.cardinality == RelationshipCardinality.ONE_TO_MANY
        else RelationshipCardinality.ONE_TO_MANY
    )
    return _Shape(
        source_entity=shape.source_entity,
        source_field=shape.source_field,
        target_entity=shape.target_entity,
        target_field=shape.target_field,
        cardinality=opposite,
        junction_entity=None,
    )


def _fk_and_referenced(shape: _Shape) -> tuple[str, str, str, str]:
    if shape.cardinality == RelationshipCardinality.ONE_TO_MANY:
        return (shape.target_entity, shape.target_field, shape.source_entity, shape.source_field)
    return (shape.source_entity, shape.source_field, shape.target_entity, shape.target_field)


def _shape_identity(shape: _Shape) -> _Identity:
    return _fk_and_referenced(shape)


def _arrangement_ok(
    registry: Registry,
    fk_entity: str,
    fk_field: str,
    referenced_entity: str,
    referenced_field: str,
) -> bool:
    return _is_foreign_key(registry, fk_entity, fk_field, referenced_entity) and _is_reference_target(
        registry, referenced_entity, referenced_field
    )


def _known_field(registry: Registry, entity_key: str, field_name: str) -> CanonicalField:
    try:
        entity = registry.entity_for(entity_key)
    except KeyError as exc:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            f"Unknown entity {entity_key}.",
        ) from exc
    try:
        return entity.field_for(field_name)
    except KeyError as exc:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            f"Unknown field {entity_key}.{field_name}.",
        ) from exc


def _is_reference_target(registry: Registry, entity_key: str, field_name: str) -> bool:
    try:
        entity = registry.entity_for(entity_key)
        field = entity.field_for(field_name)
    except KeyError:
        return False
    if field.identifier_role == IdentifierRole.PRIMARY:
        return True
    return field_name in _operational_unique_fields().get(entity.key, frozenset())


def _is_foreign_key(registry: Registry, entity_key: str, field_name: str, referenced_entity: str) -> bool:
    try:
        field = registry.entity_for(entity_key).field_for(field_name)
    except KeyError:
        return False
    return field.data_type == FieldType.REF and field.ref_target == referenced_entity


def _field_is_unique(registry: Registry, entity_key: str, field_name: str) -> bool:
    try:
        field = registry.entity_for(entity_key).field_for(field_name)
    except KeyError:
        return False
    if field.identifier_role == IdentifierRole.PRIMARY:
        return True
    return field_name in _operational_unique_fields().get(entity_key, frozenset())


@lru_cache
def _operational_unique_fields() -> dict[str, frozenset[str]]:
    """Business keys declared unique in the operational schema, ignoring the surrogate id."""

    found: dict[str, set[str]] = {entity: set() for entity in _TABLE_ENTITIES.values()}
    tables = {mapper.local_table.name: mapper.local_table for mapper in Base.registry.mappers}
    for table_name, entity in _TABLE_ENTITIES.items():
        table = tables.get(table_name)
        if table is None:
            continue
        for constraint in table.constraints:
            if not isinstance(constraint, UniqueConstraint):
                continue
            names = [column.name for column in constraint.columns]
            business = [name for name in names if name not in {"id", "workspace_id"}]
            if len(business) == 1 and set(names) <= {business[0], "workspace_id"}:
                found[entity].add(business[0])
    return {key: frozenset(value) for key, value in found.items()}


def _validate_many_to_many(session: Session, job: ImportJob, shape: _Shape) -> tuple[CanonicalField, CanonicalField]:
    registry = get_registry()
    junction_name = shape.junction_entity or ""
    try:
        junction = registry.entity_for(junction_name)
    except KeyError as exc:
        raise RelationshipDefinitionError(
            "invalid_relationship",
            f"Unknown entity {junction_name}.",
        ) from exc
    _known_field(registry, shape.source_entity, shape.source_field)
    _known_field(registry, shape.target_entity, shape.target_field)
    if not _is_reference_target(registry, shape.source_entity, shape.source_field):
        raise RelationshipDefinitionError(
            "target_field_not_reference_key",
            f"{shape.source_entity}.{shape.source_field} is not a reference key.",
        )
    if not _is_reference_target(registry, shape.target_entity, shape.target_field):
        raise RelationshipDefinitionError(
            "target_field_not_reference_key",
            f"{shape.target_entity}.{shape.target_field} is not a reference key.",
        )
    classified, mapped = _job_mapping_index(session, job)
    if junction.key not in classified:
        raise RelationshipDefinitionError(
            "junction_unassigned",
            f"{junction.key} is not a classified sheet in this import.",
        )
    primary = junction.primary_field()
    if (junction.key, primary.name) not in mapped:
        raise RelationshipDefinitionError(
            "junction_field_missing",
            f"Junction {junction.key} has no mapped primary identifier.",
        )
    source_ref = _one_mapped_ref(junction, shape.source_entity, mapped)
    target_ref = _one_mapped_ref(junction, shape.target_entity, mapped)
    if source_ref is None or target_ref is None or source_ref.name == target_ref.name:
        raise RelationshipDefinitionError(
            "junction_field_missing",
            f"Junction {junction.key} has no mapped reference to one or both ends.",
        )
    return source_ref, target_ref


def _one_mapped_ref(
    junction: CanonicalEntity,
    end_entity: str,
    mapped: set[tuple[str, str]],
) -> CanonicalField | None:
    matches = [
        field
        for field in junction.fields
        if field.data_type == FieldType.REF
        and field.ref_target == end_entity
        and (junction.key, field.name) in mapped
    ]
    if len(matches) != 1:
        return None
    return matches[0]


def _job_mapping_index(session: Session, job: ImportJob) -> tuple[set[str], set[tuple[str, str]]]:
    sheets = _sheets(session, job)
    classified = {
        sheet.classified_entity
        for sheet in sheets
        if sheet.classified_entity
    }
    by_sheet = {
        sheet.name: sheet.classified_entity
        for sheet in sheets
        if sheet.classified_entity
    }
    mapped = set(_mapped_fields(session, job, by_sheet))
    return classified, mapped


def _assert_legs_adoptable(
    session: Session,
    job: ImportJob,
    shape: _Shape,
    refs: tuple[CanonicalField, CanonicalField],
    parent_id: UUID,
) -> None:
    """Reject a many-to-many save before a parent row is inserted."""

    assert shape.junction_entity is not None
    _require_adoptable(
        session,
        job,
        (shape.junction_entity, refs[0].name, shape.source_entity, shape.source_field),
        parent_id,
    )
    _require_adoptable(
        session,
        job,
        (shape.junction_entity, refs[1].name, shape.target_entity, shape.target_field),
        parent_id,
    )


def _adopt_legs(
    session: Session,
    job: ImportJob,
    parent: ImportRelationshipDefinition,
    refs: tuple[CanonicalField, CanonicalField],
) -> None:
    source_identity = _leg_identity(parent, refs[0], parent.source_entity, parent.source_field)
    target_identity = _leg_identity(parent, refs[1], parent.target_entity, parent.target_field)
    source_leg = _require_adoptable(session, job, source_identity, parent.id)
    target_leg = _require_adoptable(session, job, target_identity, parent.id)
    if source_leg.id == target_leg.id:
        raise RelationshipDefinitionError(
            "junction_leg_missing",
            "The junction references do not resolve to two direct relationships.",
            409,
        )
    _attach_leg(source_leg, parent)
    _attach_leg(target_leg, parent)


def _leg_identity(
    parent: ImportRelationshipDefinition,
    ref: CanonicalField,
    end_entity: str,
    end_field: str,
) -> _Identity:
    assert parent.junction_entity is not None
    return (parent.junction_entity, ref.name, end_entity, end_field)


def _require_adoptable(
    session: Session,
    job: ImportJob,
    identity: _Identity,
    parent_id: UUID,
) -> ImportRelationshipDefinition:
    row = _row_for_identity(session, job, identity)
    label = f"{identity[0]}.{identity[1]}"
    if row is None or not _is(row.role, RelationshipDefinitionRole.DIRECT) and not _is(
        row.role, RelationshipDefinitionRole.JUNCTION_FK
    ):
        raise RelationshipDefinitionError(
            "junction_leg_missing",
            f"No direct relationship is stored for {label}.",
            409,
        )
    if _is(row.role, RelationshipDefinitionRole.JUNCTION_FK):
        if row.parent_definition_id == parent_id:
            return row
        _raise_owned(row)
    if _is(row.status, RelationshipDefinitionStatus.SUGGESTED):
        raise RelationshipDefinitionError(
            "relationships_need_review",
            f"Review {label} before including it in a many-to-many relationship.",
            409,
        )
    if _is(row.status, RelationshipDefinitionStatus.REJECTED):
        raise RelationshipDefinitionError(
            "relationship_rejected",
            f"{label} is rejected and cannot be adopted.",
            409,
        )
    if not _is(row.status, RelationshipDefinitionStatus.TRUSTED) and not _is(
        row.status, RelationshipDefinitionStatus.APPROVED
    ):
        raise RelationshipDefinitionError(
            "junction_leg_missing",
            f"No adoptable direct relationship is stored for {label}.",
            409,
        )
    if _text(row.cardinality) != RelationshipCardinality.MANY_TO_ONE.value:
        raise RelationshipDefinitionError(
            "junction_leg_missing",
            f"{label} is not a many-to-one foreign key that can be adopted.",
            409,
        )
    return row


def _raise_owned(row: ImportRelationshipDefinition) -> None:
    raise RelationshipDefinitionError(
        "relationship_already_owned",
        f"This foreign key belongs to relationship {row.parent_definition_id}.",
        409,
    )


def _attach_leg(leg: ImportRelationshipDefinition, parent: ImportRelationshipDefinition) -> None:
    if _is(leg.role, RelationshipDefinitionRole.JUNCTION_FK) and leg.parent_definition_id == parent.id:
        return
    leg.prior_direct = {
        "status": _text(leg.status),
        "confirmed_by": None if leg.confirmed_by is None else _text(leg.confirmed_by),
        "user_modified": bool(leg.user_modified),
        "review_required": bool(leg.review_required),
    }
    leg.role = RelationshipDefinitionRole.JUNCTION_FK
    leg.parent_definition_id = parent.id


def _legs_attached(
    session: Session,
    job: ImportJob,
    parent: ImportRelationshipDefinition,
    refs: tuple[CanonicalField, CanonicalField],
) -> bool:
    source = _row_for_identity(
        session,
        job,
        _leg_identity(parent, refs[0], parent.source_entity, parent.source_field),
    )
    target = _row_for_identity(
        session,
        job,
        _leg_identity(parent, refs[1], parent.target_entity, parent.target_field),
    )
    return (
        source is not None
        and target is not None
        and source.parent_definition_id == parent.id
        and target.parent_definition_id == parent.id
    )


def _release_legs(session: Session, job: ImportJob, parent: ImportRelationshipDefinition) -> None:
    legs = session.scalars(
        select(ImportRelationshipDefinition).where(
            ImportRelationshipDefinition.job_id == job.id,
            ImportRelationshipDefinition.workspace_id == job.workspace_id,
            ImportRelationshipDefinition.mapping_revision == job.mapping_revision,
            ImportRelationshipDefinition.parent_definition_id == parent.id,
        )
    ).all()
    for leg in legs:
        prior = leg.prior_direct if isinstance(leg.prior_direct, dict) else {}
        status = str(prior.get("status") or RelationshipDefinitionStatus.SUGGESTED.value)
        confirmed = prior.get("confirmed_by")
        leg.status = RelationshipDefinitionStatus(status)
        leg.confirmed_by = None if confirmed in (None, "") else RelationshipConfirmation(str(confirmed))
        leg.user_modified = bool(prior.get("user_modified"))
        leg.review_required = bool(prior.get("review_required"))
        leg.role = RelationshipDefinitionRole.DIRECT
        leg.parent_definition_id = None
        leg.prior_direct = None


def _matching_parent(
    session: Session,
    job: ImportJob,
    shape: _Shape,
) -> ImportRelationshipDefinition | None:
    wanted = {(shape.source_entity, shape.source_field), (shape.target_entity, shape.target_field)}
    parents = session.scalars(
        select(ImportRelationshipDefinition).where(
            ImportRelationshipDefinition.job_id == job.id,
            ImportRelationshipDefinition.workspace_id == job.workspace_id,
            ImportRelationshipDefinition.mapping_revision == job.mapping_revision,
            ImportRelationshipDefinition.role == RelationshipDefinitionRole.MANY_TO_MANY,
            ImportRelationshipDefinition.junction_entity == shape.junction_entity,
        )
    ).all()
    for parent in parents:
        ends = {(parent.source_entity, parent.source_field), (parent.target_entity, parent.target_field)}
        if ends == wanted:
            return parent
    return None


def _row_for_identity(
    session: Session,
    job: ImportJob,
    identity: _Identity,
) -> ImportRelationshipDefinition | None:
    return session.scalar(
        select(ImportRelationshipDefinition).where(
            ImportRelationshipDefinition.job_id == job.id,
            ImportRelationshipDefinition.workspace_id == job.workspace_id,
            ImportRelationshipDefinition.mapping_revision == job.mapping_revision,
            ImportRelationshipDefinition.fk_entity == identity[0],
            ImportRelationshipDefinition.fk_field == identity[1],
            ImportRelationshipDefinition.referenced_entity == identity[2],
            ImportRelationshipDefinition.referenced_field == identity[3],
        )
    )


def _same_direct_arrow(row: ImportRelationshipDefinition, shape: _Shape) -> bool:
    return (
        row.source_entity == shape.source_entity
        and row.source_field == shape.source_field
        and row.target_entity == shape.target_entity
        and row.target_field == shape.target_field
        and _text(row.cardinality) == shape.cardinality.value
    )


def _same_orientation(row: ImportRelationshipDefinition, shape: _Shape) -> bool:
    return (
        row.source_entity == shape.source_entity
        and row.source_field == shape.source_field
        and row.target_entity == shape.target_entity
        and row.target_field == shape.target_field
        and row.junction_entity == shape.junction_entity
        and _text(row.cardinality) == shape.cardinality.value
    )


def _parent_ends_changed(row: ImportRelationshipDefinition, shape: _Shape) -> bool:
    current = {(row.source_entity, row.source_field), (row.target_entity, row.target_field)}
    requested = {(shape.source_entity, shape.source_field), (shape.target_entity, shape.target_field)}
    return current != requested or row.junction_entity != shape.junction_entity


def _assign_direct_shape(
    row: ImportRelationshipDefinition,
    shape: _Shape,
    identity: _Identity,
) -> None:
    row.source_entity = shape.source_entity
    row.source_field = shape.source_field
    row.target_entity = shape.target_entity
    row.target_field = shape.target_field
    row.cardinality = shape.cardinality
    row.fk_entity, row.fk_field, row.referenced_entity, row.referenced_field = identity
    row.junction_entity = None
    row.dangling = _dangling_for_identity(identity)


def _assign_parent_orientation(row: ImportRelationshipDefinition, shape: _Shape) -> None:
    row.source_entity = shape.source_entity
    row.source_field = shape.source_field
    row.target_entity = shape.target_entity
    row.target_field = shape.target_field
    row.cardinality = RelationshipCardinality.MANY_TO_MANY
    row.junction_entity = shape.junction_entity
    row.fk_entity = None
    row.fk_field = None
    row.referenced_entity = None
    row.referenced_field = None


def _dangling_for_identity(identity: _Identity) -> RelationshipDangling:
    registry = get_registry()
    entity = registry.entity_for(identity[0])
    return _dangling(entity, entity.field_for(identity[1]))


def _registry_would_recreate(row: ImportRelationshipDefinition) -> bool:
    identity = _identity(row)
    if identity is None:
        return False
    return _registry_would_recreate_identity(identity)


def _registry_would_recreate_identity(identity: _Identity) -> bool:
    registry = get_registry()
    try:
        entity = registry.entity_for(identity[0])
        relationship = _relationship(entity, identity[1])
        if relationship is None:
            return False
        target = registry.entity_for(relationship.target_entity)
    except KeyError:
        return False
    return (
        relationship.target_entity == identity[2]
        and target.primary_field().name == identity[3]
    )


def _material_signature(session: Session, job: ImportJob) -> frozenset[tuple[object, ...]]:
    return frozenset(_material_key(row) for row in _rows_for_job(session, job))


def _material_key(row: ImportRelationshipDefinition) -> tuple[object, ...]:
    return (
        str(row.id),
        _text(row.role),
        _text(row.status),
        _text(row.cardinality),
        row.source_entity,
        row.source_field,
        row.target_entity,
        row.target_field,
        row.fk_entity,
        row.fk_field,
        row.referenced_entity,
        row.referenced_field,
        row.junction_entity,
        None if row.parent_definition_id is None else str(row.parent_definition_id),
    )


def _drop_resolution_if_changed(
    session: Session,
    job: ImportJob,
    before: frozenset[tuple[object, ...]],
) -> None:
    """Delete the current snapshot when identity, status, cardinality, endpoints, or legs changed.

    Evidence-only edits keep the snapshot. Preview rows cascade through the
    resolution foreign key. The caller commits both writes together.
    """

    session.flush()
    if _material_signature(session, job) == before:
        return
    session.execute(
        delete(RelationshipResolution).where(
            RelationshipResolution.job_id == job.id,
            RelationshipResolution.workspace_id == job.workspace_id,
            RelationshipResolution.mapping_revision == job.mapping_revision,
        )
    )
    session.flush()
