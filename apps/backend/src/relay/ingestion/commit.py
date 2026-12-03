"""Commit a current preview in one transaction.

The caller owns the transaction. A failure before that commit leaves the job
confirmed and the preview in place. Operational rows are inserted only after
the recomputed plan matches the stored preview and has no blocking issue.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql.sqltypes import Date, DateTime, Numeric

from relay.ingestion.preview_store import PreviewError, _load_job, _plan
from relay.ingestion.relationship_store import ResolutionError, load_resolution
from relay.models import ImportJob, ImportPreview, ImportProvenance, SchemaVersion, Workspace
from relay.models.enums import ImportJobStatus, ProvenanceAction
from relay.models.operational import (
    Approval as ApprovalRow,
    Client as ClientRow,
    ClientTicket as ClientTicketRow,
    Employee as EmployeeRow,
    ExpenseClaim as ExpenseClaimRow,
    Feedback as FeedbackRow,
    HrRequest as HrRequestRow,
    Invoice as InvoiceRow,
    Meeting as MeetingRow,
    Payment as PaymentRow,
    Vendor as VendorRow,
    VendorTicket as VendorTicketRow,
)

CommitError = PreviewError

_MODELS = {
    "employee": EmployeeRow,
    "hr_request": HrRequestRow,
    "vendor": VendorRow,
    "vendor_ticket": VendorTicketRow,
    "expense_claim": ExpenseClaimRow,
    "approval": ApprovalRow,
    "client": ClientRow,
    "client_ticket": ClientTicketRow,
    "meeting": MeetingRow,
    "feedback": FeedbackRow,
    "invoice": InvoiceRow,
    "payment": PaymentRow,
}


@dataclass(frozen=True)
class CommitSummary:
    job_id: UUID
    status: str
    mapping_revision: int
    schema_version: str
    inserted_count: int
    entity_counts: tuple[tuple[str, int], ...]
    warning_count: int
    skipped_sheets: tuple[str, ...]
    imported_at: datetime | None


def commit_preview(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    temp_root: Path,
) -> CommitSummary:
    session.scalar(select(Workspace.id).where(Workspace.id == workspace_id).with_for_update())
    session.scalar(select(ImportJob.id).where(ImportJob.id == job_id).with_for_update())
    job = _load_job(session, job_id)
    if job is None or job.workspace_id != workspace_id:
        raise CommitError("import_not_found", "Import job does not exist.", 404)
    _require_committable(job)
    if session.scalar(select(ImportPreview.id).where(ImportPreview.job_id == job.id)) is None:
        raise CommitError("preview_required", "Generate a preview before committing this import.", 409)
    resolution = _resolution(session, job)
    preview = _preview(session, job, resolution)
    if preview.source_sha256.lower() != job.sha256.lower():
        raise CommitError("source_unavailable", "The stored file does not match the preview.")
    plan = _checked_plan(session, job, resolution, preview, temp_root)
    job.status = ImportJobStatus.COMMITTING
    try:
        session.flush()
    except IntegrityError as exc:
        raise CommitError("commit_in_progress", "Another import is already committing.") from exc
    fresh = _checked_plan(session, job, resolution, preview, temp_root)
    if fresh.content_hash != plan.content_hash:
        raise CommitError("preview_stale", "The preview no longer matches the workspace.")
    _insert_rows(session, job, resolution, preview, fresh)
    job.status = ImportJobStatus.COMMITTED
    session.flush()
    return _summary(session, job)


def load_commit(session: Session, workspace_id: UUID, job_id: UUID) -> CommitSummary:
    job = session.scalar(
        select(ImportJob).where(ImportJob.id == job_id, ImportJob.workspace_id == workspace_id)
    )
    if job is None:
        raise CommitError("import_not_found", "Import job does not exist.", 404)
    if _text(job.status) != ImportJobStatus.COMMITTED.value:
        raise CommitError("not_committed", "This import has not been committed.", 409)
    return _summary(session, job)


def _checked_plan(session: Session, job: ImportJob, resolution, preview: ImportPreview, temp_root: Path):
    try:
        plan = _plan(session, job, resolution, temp_root)
    except ResolutionError as exc:
        raise CommitError(exc.code, exc.message, exc.status_code) from exc
    if plan.content_hash != preview.content_hash:
        raise CommitError("preview_stale", "The preview no longer matches the source file.")
    if not plan.ready_to_commit:
        raise CommitError("preview_blocked", "The preview has blocking issues and was not imported.")
    return plan


def _insert_rows(session: Session, job: ImportJob, resolution, preview: ImportPreview, plan) -> None:
    grouped: dict[str, list] = {}
    for row in plan.records_to_insert:
        grouped.setdefault(row.entity_type, []).append(row)
    order = [name for name in resolution.dependency_order if name in grouped]
    for name in grouped:
        if name not in order:
            order.append(name)
    profile = job.mapping_profile
    assert profile is not None
    for entity_name in order:
        created = []
        for preview_row in grouped[entity_name]:
            model = _MODELS[entity_name]
            record = model(id=uuid4(), workspace_id=job.workspace_id, custom_attributes={})
            custom: dict[str, str] = {}
            sources = []
            for field in preview_row.fields:
                sources.append(
                    {
                        "name": field.name,
                        "kind": field.kind,
                        "source_field": field.source_field,
                        "raw": field.raw,
                    }
                )
                if field.kind == "custom":
                    if isinstance(field.value, str):
                        custom[field.name] = field.value
                    continue
                if field.name not in record.__table__.columns:
                    continue
                setattr(record, field.name, _coerce(record.__table__.columns[field.name], field.value))
            record.custom_attributes = custom
            created.append((record, preview_row, sources, custom))
        session.add_all(record for record, *_rest in created)
        session.flush()
        for record, preview_row, sources, custom in created:
            session.add(
                ImportProvenance(
                    job_id=job.id,
                    workspace_id=job.workspace_id,
                    entity_type=entity_name,
                    canonical_row_id=record.id,
                    source_sheet=preview_row.sheet_name,
                    source_row=preview_row.source_row,
                    source_identifier=preview_row.source_identifier or "",
                    action=ProvenanceAction.INSERT,
                    new_hash=_row_hash(sources, custom),
                    mapping_profile_id=profile.id,
                    mapping_revision=job.mapping_revision,
                    schema_version_id=profile.schema_version_id,
                    resolution_id=resolution.id,
                    preview_id=preview.id,
                    field_sources=sources,
                )
            )
        session.flush()


def _summary(session: Session, job: ImportJob) -> CommitSummary:
    rows = tuple(
        session.scalars(select(ImportProvenance).where(ImportProvenance.job_id == job.id)).all()
    )
    counts: dict[str, int] = {}
    imported_at = None
    for row in rows:
        counts[row.entity_type] = counts.get(row.entity_type, 0) + 1
        if imported_at is None or row.imported_at > imported_at:
            imported_at = row.imported_at
    preview = session.scalar(select(ImportPreview).where(ImportPreview.job_id == job.id))
    schema_version = ""
    if rows:
        schema_version = session.scalar(
            select(SchemaVersion.version).where(SchemaVersion.id == rows[0].schema_version_id)
        ) or ""
    return CommitSummary(
        job_id=job.id,
        status=_text(job.status),
        mapping_revision=job.mapping_revision,
        schema_version=schema_version,
        inserted_count=len(rows),
        entity_counts=tuple(sorted(counts.items())),
        warning_count=preview.warning_count if preview is not None else 0,
        skipped_sheets=tuple(preview.skipped_sheets) if preview is not None else (),
        imported_at=imported_at,
    )


def _require_committable(job: ImportJob) -> None:
    status = _text(job.status)
    if status == ImportJobStatus.COMMITTED.value:
        raise CommitError("already_committed", "This import has already been committed.", 409)
    if status == ImportJobStatus.COMMITTING.value:
        raise CommitError("commit_in_progress", "Another import is already committing.", 409)
    if status != ImportJobStatus.CONFIRMED.value or job.mapping_revision < 1:
        if status in {
            ImportJobStatus.RECEIVED.value,
            ImportJobStatus.NEEDS_REVIEW.value,
            ImportJobStatus.FAILED.value,
        }:
            raise CommitError("mapping_locked", "This import cannot be committed.", 409)
        raise CommitError("mapping_not_confirmed", "Confirm the import before committing it.", 409)
    if job.mapping_profile is None:
        raise CommitError("mapping_not_confirmed", "Confirm the import before committing it.", 409)


def _resolution(session: Session, job: ImportJob):
    try:
        return load_resolution(session, job.workspace_id, job.id)
    except ResolutionError as exc:
        raise CommitError(exc.code, exc.message, exc.status_code) from exc


def _preview(session: Session, job: ImportJob, resolution) -> ImportPreview:
    preview = session.scalar(select(ImportPreview).where(ImportPreview.job_id == job.id))
    profile = job.mapping_profile
    if preview is None or profile is None:
        raise CommitError("preview_required", "Generate a preview before committing this import.", 409)
    if (
        preview.mapping_revision != job.mapping_revision
        or preview.resolution_id != resolution.id
        or preview.mapping_profile_id != profile.id
        or preview.schema_version_id != profile.schema_version_id
        or preview.workspace_id != job.workspace_id
    ):
        raise CommitError("preview_stale", "The preview does not match the current mapping.")
    return preview


def _coerce(column, value: object) -> object:
    if value is None:
        return None
    if isinstance(column.type, DateTime):
        return datetime.fromisoformat(str(value))
    if isinstance(column.type, Date):
        return date.fromisoformat(str(value))
    if isinstance(column.type, Numeric):
        return Decimal(str(value))
    return value


def _row_hash(sources: list[dict[str, object]], custom: dict[str, str]) -> str:
    payload = json.dumps({"custom": custom, "fields": sources}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _text(value: object) -> str:
    return value.value if hasattr(value, "value") else str(value)


