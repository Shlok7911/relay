"""Build and read an import preview for the current mapping revision.

The job row stays locked while the previous preview is replaced. Preview does
not insert operational rows. The caller commits.
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from relay.ingestion.issues import delete_ingestion_issues
from relay.ingestion.preview import MappedColumn, PreviewPlan, build_preview
from relay.ingestion.relationship_store import (
    ResolutionError,
    _source_sheets,
    load_resolution,
)
from relay.models import (
    Approval,
    Client,
    ClientTicket,
    DatasetSheet,
    Employee,
    ExpenseClaim,
    Feedback,
    HrRequest,
    ImportIssue,
    ImportJob,
    ImportPreview,
    ImportPreviewRow,
    ImportRelationshipDefinition,
    ImportRelationshipDetection,
    Invoice,
    MappingProfile,
    Meeting,
    Payment,
    RelationshipLink,
    UploadedDataset,
    Vendor,
    VendorTicket,
)
from relay.models.enums import (
    ImportJobStatus,
    IssueOrigin,
    IssueSeverity,
    PreviewAction,
    RelationshipDefinitionRole,
    RelationshipDefinitionStatus,
    RowOutcome,
)
from relay.registry.catalog import SCHEMA_VERSION, get_registry
from relay.schemas.relationships import ResolvedIssue, ResolvedLink

# Re-export the resolution error so routes share one code path.
PreviewError = ResolutionError

_IDENTIFIERS = (
    ("employee", Employee, Employee.employee_id),
    ("hr_request", HrRequest, HrRequest.hr_request_id),
    ("vendor", Vendor, Vendor.vendor_id),
    ("vendor_ticket", VendorTicket, VendorTicket.vendor_ticket_id),
    ("expense_claim", ExpenseClaim, ExpenseClaim.expense_claim_id),
    ("approval", Approval, Approval.approval_id),
    ("client", Client, Client.client_id),
    ("client_ticket", ClientTicket, ClientTicket.client_ticket_id),
    ("meeting", Meeting, Meeting.meeting_id),
    ("feedback", Feedback, Feedback.feedback_id),
    ("invoice", Invoice, Invoice.invoice_id),
    ("payment", Payment, Payment.payment_id),
)


@dataclass(frozen=True)
class PreviewSummary:
    job_id: UUID
    mapping_revision: int
    resolution_id: UUID
    schema_version: str
    source_sha256: str
    content_hash: str
    insert_count: int
    reject_count: int
    update_count: int
    unchanged_count: int
    blocking_count: int
    warning_count: int
    ready_to_commit: bool
    skipped_sheets: tuple[str, ...]
    entity_counts: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class PreviewPage:
    summary: PreviewSummary
    rows: tuple[ImportPreviewRow, ...]
    total: int


def existing_identifiers(session: Session, workspace_id: UUID) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for key, model, column in _IDENTIFIERS:
        found[key] = set(
            session.scalars(select(column).where(model.workspace_id == workspace_id)).all()
        )
    return found


def generate_preview(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    temp_root,
) -> PreviewSummary:
    session.scalar(select(ImportJob.id).where(ImportJob.id == job_id).with_for_update())
    job = _load_job(session, job_id)
    _require_open_job(job, workspace_id)
    assert job is not None
    resolution = _current_resolution(session, job)
    plan = _plan(session, job, resolution, temp_root)
    _replace_preview(session, job, resolution, plan)
    return _summary(job, resolution, plan)


def get_preview(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    *,
    sheet_name: str | None = None,
    outcome: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> PreviewPage:
    job = session.scalar(
        select(ImportJob).where(ImportJob.id == job_id, ImportJob.workspace_id == workspace_id)
    )
    if job is None:
        raise PreviewError("import_not_found", "Import job does not exist.", 404)
    preview = session.scalar(
        select(ImportPreview)
        .where(
            ImportPreview.job_id == job.id,
            ImportPreview.mapping_revision == job.mapping_revision,
        )
        .options(selectinload(ImportPreview.rows))
    )
    if preview is None:
        raise PreviewError("preview_not_found", "This import has no current preview.", 404)
    resolution = _current_resolution(session, job)
    if preview.resolution_id != resolution.id:
        raise PreviewError("preview_not_found", "This import has no current preview.", 404)
    statement = select(ImportPreviewRow).where(ImportPreviewRow.preview_id == preview.id)
    count_statement = select(func.count()).select_from(ImportPreviewRow).where(
        ImportPreviewRow.preview_id == preview.id
    )
    if sheet_name is not None:
        statement = statement.where(ImportPreviewRow.sheet_name == sheet_name)
        count_statement = count_statement.where(ImportPreviewRow.sheet_name == sheet_name)
    if outcome is not None:
        statement = statement.where(ImportPreviewRow.row_outcome == RowOutcome(outcome))
        count_statement = count_statement.where(ImportPreviewRow.row_outcome == RowOutcome(outcome))
    total = session.scalar(count_statement) or 0
    rows = tuple(
        session.scalars(
            statement.order_by(ImportPreviewRow.sheet_name, ImportPreviewRow.source_row)
            .limit(limit)
            .offset(offset)
        ).all()
    )
    summary = PreviewSummary(
        job_id=job.id,
        mapping_revision=preview.mapping_revision,
        resolution_id=preview.resolution_id,
        schema_version=resolution.schema_version.version,
        source_sha256=preview.source_sha256,
        content_hash=preview.content_hash,
        insert_count=preview.insert_count,
        reject_count=preview.reject_count,
        update_count=preview.update_count,
        unchanged_count=preview.unchanged_count,
        blocking_count=preview.blocking_count,
        warning_count=preview.warning_count,
        ready_to_commit=preview.blocking_count == 0 and preview.reject_count == 0,
        skipped_sheets=tuple(preview.skipped_sheets),
        entity_counts=_entity_counts(preview),
    )
    return PreviewPage(summary=summary, rows=rows, total=total)


def _plan(session: Session, job: ImportJob, resolution, temp_root) -> PreviewPlan:
    profile = job.mapping_profile
    assert profile is not None
    sheets = _source_sheets(job, temp_root)
    links = tuple(
        session.scalars(
            select(RelationshipLink).where(RelationshipLink.resolution_id == resolution.id)
        ).all()
    )
    issues = tuple(
        session.scalars(
            select(ImportIssue).where(ImportIssue.resolution_id == resolution.id)
        ).all()
    )
    mappings = tuple(
        MappedColumn(
            sheet_name=mapping.sheet_name,
            source_field=mapping.source_field,
            canonical_entity=mapping.canonical_entity,
            canonical_field=mapping.canonical_field,
            disposition=_text(mapping.disposition),
            transform_spec=mapping.transform_spec,
        )
        for mapping in profile.field_mappings
    )
    links = tuple(_link(row) for row in links)
    issues = tuple(_issue(row) for row in issues)
    return build_preview(
        sheets,
        mappings,
        links,
        issues,
        get_registry(),
        existing_identifiers(session, job.workspace_id),
        entity_cycles=tuple(tuple(cycle) for cycle in resolution.entity_cycles),
        blocked_entities=tuple(resolution.blocked_entities),
        omitted_optional_fields=_omitted_optional_fields(session, job),
    )


def _omitted_optional_fields(session: Session, job: ImportJob) -> frozenset[tuple[str, str]]:
    """Rejected optional foreign keys, and only after this revision has been detected."""

    detected = session.scalar(
        select(ImportRelationshipDetection.id).where(
            ImportRelationshipDetection.job_id == job.id,
            ImportRelationshipDetection.workspace_id == job.workspace_id,
            ImportRelationshipDetection.mapping_revision == job.mapping_revision,
        )
    )
    if detected is None:
        return frozenset()
    rows = session.scalars(
        select(ImportRelationshipDefinition).where(
            ImportRelationshipDefinition.job_id == job.id,
            ImportRelationshipDefinition.workspace_id == job.workspace_id,
            ImportRelationshipDefinition.mapping_revision == job.mapping_revision,
            ImportRelationshipDefinition.role == RelationshipDefinitionRole.DIRECT,
            ImportRelationshipDefinition.status == RelationshipDefinitionStatus.REJECTED,
        )
    ).all()
    registry = get_registry()
    omitted: set[tuple[str, str]] = set()
    for row in rows:
        if not row.fk_entity or not row.fk_field:
            continue
        try:
            field = registry.entity_for(row.fk_entity).field_for(row.fk_field)
        except KeyError:
            continue
        if not field.required:
            omitted.add((row.fk_entity, row.fk_field))
    return frozenset(omitted)


def _replace_preview(session: Session, job: ImportJob, resolution, plan: PreviewPlan) -> ImportPreview:
    delete_ingestion_issues(session, job.id, mapping_revision=job.mapping_revision)
    session.execute(delete(ImportPreview).where(ImportPreview.job_id == job.id))
    session.flush()
    profile = job.mapping_profile
    assert profile is not None
    preview = ImportPreview(
        job_id=job.id,
        workspace_id=job.workspace_id,
        mapping_revision=job.mapping_revision,
        resolution_id=resolution.id,
        mapping_profile_id=profile.id,
        schema_version_id=profile.schema_version_id,
        source_sha256=job.sha256,
        content_hash=plan.content_hash,
        insert_count=plan.insert_count,
        update_count=plan.update_count,
        unchanged_count=plan.unchanged_count,
        reject_count=plan.reject_count,
        blocking_count=plan.blocking_count,
        warning_count=plan.warning_count,
        skipped_sheets=list(plan.skipped_sheets),
    )
    session.add(preview)
    session.flush()
    for row in plan.rows:
        session.add(
            ImportPreviewRow(
                preview_id=preview.id,
                sheet_name=row.sheet_name,
                source_row=row.source_row,
                entity_type=row.entity_type,
                source_identifier=row.source_identifier,
                proposed_action=PreviewAction(row.proposed_action),
                row_outcome=RowOutcome(row.row_outcome),
                fields=[_field_document(item) for item in row.fields],
            )
        )
    for issue in plan.issues:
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
                origin=IssueOrigin.INGESTION,
                resolution_id=None,
                mapping_revision=job.mapping_revision,
            )
        )
    session.flush()
    return preview


def _field_document(field) -> dict[str, object]:
    return {
        "kind": field.kind,
        "name": field.name,
        "source_field": field.source_field,
        "raw": field.raw,
        "value": field.value,
    }


def _summary(job: ImportJob, resolution, plan: PreviewPlan) -> PreviewSummary:
    return PreviewSummary(
        job_id=job.id,
        mapping_revision=job.mapping_revision,
        resolution_id=resolution.id,
        schema_version=resolution.schema_version.version,
        source_sha256=job.sha256,
        content_hash=plan.content_hash,
        insert_count=plan.insert_count,
        reject_count=plan.reject_count,
        update_count=plan.update_count,
        unchanged_count=plan.unchanged_count,
        blocking_count=plan.blocking_count,
        warning_count=plan.warning_count,
        ready_to_commit=plan.ready_to_commit,
        skipped_sheets=plan.skipped_sheets,
        entity_counts=plan.entity_insert_counts,
    )


def _entity_counts(preview: ImportPreview) -> tuple[tuple[str, int], ...]:
    counts: dict[str, int] = {}
    for row in preview.rows:
        if _text(row.proposed_action) == PreviewAction.INSERT.value and row.entity_type:
            counts[row.entity_type] = counts.get(row.entity_type, 0) + 1
    return tuple(sorted(counts.items()))


def _current_resolution(session: Session, job: ImportJob):
    try:
        return load_resolution(session, job.workspace_id, job.id)
    except ResolutionError:
        raise


def _require_open_job(job: ImportJob | None, workspace_id: UUID) -> None:
    if job is None or job.workspace_id != workspace_id:
        raise PreviewError("import_not_found", "Import job does not exist.", 404)
    status = _text(job.status)
    if status in {ImportJobStatus.COMMITTING.value, ImportJobStatus.COMMITTED.value}:
        raise PreviewError("mapping_locked", "This import can no longer be previewed.")
    if status != ImportJobStatus.CONFIRMED.value or job.mapping_revision < 1:
        raise PreviewError("mapping_not_confirmed", "Confirm the import before previewing it.")
    profile = job.mapping_profile
    if profile is None or profile.workspace_id != workspace_id or profile.schema_version is None:
        raise PreviewError("mapping_not_confirmed", "Confirm the import before previewing it.")
    if profile.schema_version.version != SCHEMA_VERSION:
        raise PreviewError(
            "schema_version_mismatch",
            "The confirmed profile is pinned to a different registry version.",
        )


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


def _text(value: object) -> str:
    return value.value if hasattr(value, "value") else str(value)


def _link(row) -> ResolvedLink:
    return ResolvedLink(
        sheet_name=row.sheet_name,
        source_row=row.source_row,
        source_field=row.source_field,
        source_entity=row.source_entity,
        source_identifier=row.source_identifier,
        canonical_field=row.canonical_field,
        target_entity=row.target_entity,
        reference_value=row.reference_value,
        normalized_value=row.normalized_value,
        status=_text(row.status),
        target_sheet=row.target_sheet,
        target_source_row=row.target_source_row,
        target_source_identifier=row.target_source_identifier,
        evidence=row.evidence,
    )


def _issue(row) -> ResolvedIssue:
    return ResolvedIssue(
        severity=_text(row.severity),
        code=row.code,
        message=row.message,
        sheet_name=row.sheet_name,
        source_row=row.source_row,
        field_name=row.field_name,
        target_entity=row.target_entity,
        target_identifier=row.target_identifier,
    )
