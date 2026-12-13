"""Upload API through preview and commit.

These routes return discovery, column profiles, relationship candidates,
suggestions, confirmed mappings, relationship resolution, previews, and
committed import summaries. Mapping assistance is a separate explicit route.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, File, Form, Query, Response, UploadFile
from pydantic import BeforeValidator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from relay.api.deps import get_mapping_model, get_session
from relay.api.errors import APIError, from_storage
from relay.api.present import import_created, saved_mapping_view, stored_sheets
from relay.api.workspace_context import WorkspaceContext, require_workspace
from relay.core.config import get_settings
from relay.ingestion.assist.provider import MappingModel
from relay.ingestion.assist.service import (
    AssistError,
    AssistResult,
    ensure_assist_readable,
    read_mapping_assist,
    request_mapping_assist,
)
from relay.ingestion.commit import CommitError, commit_preview, load_commit
from relay.ingestion.confirmation import (
    ConfirmationError,
    MappingDecision,
    apply_saved_profile,
    confirm_mappings,
    list_suggestions,
)
from relay.ingestion.preview_store import PreviewError, generate_preview, get_preview
from relay.ingestion.relationship_definitions import (
    DefinitionDocument,
    DefinitionListDocument,
    DefinitionWrite,
    RelationshipDefinitionError,
    RelationshipDetectionError,
    create_relationship_definition,
    delete_relationship_definition,
    detect_relationship_definitions,
    list_relationship_definitions,
    update_relationship_definition,
    validate_relationship_definitions,
)
from relay.ingestion.relationship_store import ResolutionError, load_resolution, resolve_job
from relay.ingestion.storage import StorageError, configured_temp_root
from relay.ingestion.uploads import accept_upload
from relay.models import (
    ColumnRelationshipCandidate,
    DatasetSheet,
    ImportIssue,
    ImportJob,
    RelationshipLink,
    RelationshipResolution,
    UploadedDataset,
)
from relay.models.enums import IssueOrigin, IssueSeverity, LinkStatus
from relay.schemas.http import (
    ImportCreated,
    ImportJobView,
    CommitSummaryView,
    EntityCount,
    IssueListView,
    IssueView,
    PreviewFieldView,
    PreviewPageView,
    PreviewRowView,
    PreviewSummaryView,
    MappingAssistRequest,
    MappingAssistAlternativeView,
    MappingAssistLatestAttemptView,
    MappingAssistSuggestionView,
    MappingAssistView,
    ApplyMappingProfileBody,
    MappingConfirmationBody,
    MappingConfirmedView,
    RelationshipDefinitionCreateBody,
    RelationshipDefinitionListView,
    RelationshipDefinitionPatchBody,
    RelationshipDefinitionView,
    RelationshipLinkListView,
    RelationshipLinkView,
    RelationshipRevisionBody,
    RelationshipSummaryView,
    SheetListView,
    SheetSuggestionsView,
    SuggestionListView,
    SuggestionView,
)

router = APIRouter(tags=["imports"])


def _blank_form_as_none(value: object) -> object:
    """Swagger and curl send an empty profile field as \"\" rather than omitting it."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


@router.post("/imports", response_model=ImportCreated, status_code=201)
def create_import(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
    file: UploadFile = File(...),
    profile_id: Annotated[
        UUID | None,
        BeforeValidator(_blank_form_as_none),
        Form(),
    ] = None,
) -> ImportCreated:
    settings = get_settings()
    payload = file.file.read(settings.upload_max_bytes + 1)
    try:
        accepted = accept_upload(
            session,
            workspace_id=context.workspace_id,
            filename=file.filename or "",
            data=payload,
            profile_id=profile_id,
            temp_root=configured_temp_root(),
            max_bytes=settings.upload_max_bytes,
        )
    except StorageError as exc:
        raise from_storage(exc) from exc
    return import_created(accepted)


@router.get("/imports/{job_id}/suggestions", response_model=SuggestionListView)
def get_import_suggestions(
    job_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> SuggestionListView:
    try:
        groups = list_suggestions(session, context.workspace_id, job_id)
    except ConfirmationError as exc:
        raise _confirmation_error(exc) from exc
    return SuggestionListView(
        job_id=job_id,
        suggestions=[
            SheetSuggestionsView(
                sheet_name=group.sheet_name,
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
                    for suggestion in group.suggestions
                ],
            )
            for group in groups
        ],
    )


@router.post("/imports/{job_id}/mapping-assist", response_model=MappingAssistView)
def post_mapping_assist(
    job_id: UUID,
    body: MappingAssistRequest | None = None,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
    model: MappingModel | None = Depends(get_mapping_model),
) -> MappingAssistView:
    request = body if body is not None else MappingAssistRequest()
    try:
        result = request_mapping_assist(
            session,
            context.workspace_id,
            job_id,
            refresh=request.refresh,
            sheet_name=request.sheet_name,
            model=model,
        )
    except AssistError as exc:
        raise _assist_error(exc) from exc
    return _assist_view(result)


@router.get("/imports/{job_id}/mapping-assist", response_model=MappingAssistView)
def get_mapping_assist(
    job_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> MappingAssistView:
    try:
        ensure_assist_readable(session, context.workspace_id, job_id)
        result = read_mapping_assist(session, context.workspace_id, job_id)
    except AssistError as exc:
        raise _assist_error(exc) from exc
    return _assist_view(result)


@router.put("/imports/{job_id}/mappings", response_model=MappingConfirmedView)
def put_import_mappings(
    job_id: UUID,
    body: MappingConfirmationBody,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> MappingConfirmedView:
    try:
        confirmed = confirm_mappings(
            session,
            context.workspace_id,
            job_id,
            tuple(
                MappingDecision(
                    sheet_name=decision.sheet_name,
                    source_field=decision.source_field,
                    disposition=decision.disposition,
                    canonical_field=decision.canonical_field,
                )
                for decision in body.decisions
            ),
            body.allow_partial,
        )
    except ConfirmationError as exc:
        raise _confirmation_error(exc) from exc
    return _confirmed_view(confirmed)


@router.post("/imports/{job_id}/mapping-profile", response_model=MappingConfirmedView)
def apply_import_mapping_profile(
    job_id: UUID,
    body: ApplyMappingProfileBody,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> MappingConfirmedView:
    try:
        confirmed = apply_saved_profile(session, context.workspace_id, job_id, body.profile_id)
    except ConfirmationError as exc:
        raise _confirmation_error(exc) from exc
    return _confirmed_view(confirmed)


def _confirmed_view(confirmed) -> MappingConfirmedView:
    return MappingConfirmedView(
        job_id=confirmed.job_id,
        status=confirmed.status,
        mapping_revision=confirmed.mapping_revision,
        mapping_profile_id=confirmed.mapping_profile_id,
        allow_partial=confirmed.allow_partial,
        mappings=[saved_mapping_view(mapping) for mapping in confirmed.mappings],
    )


@router.get("/imports/{job_id}", response_model=ImportJobView)
def get_import(
    job_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> ImportJobView:
    job = _job_or_404(session, context.workspace_id, job_id)
    sheet_count, row_count, column_count, candidate_count = _counts(session, job.id)
    return ImportJobView(
        id=job.id,
        status=_text(job.status),
        filename=job.filename,
        sha256=job.sha256,
        mapping_revision=job.mapping_revision,
        mapping_profile_id=job.mapping_profile_id,
        allow_partial=job.allow_partial,
        sheet_count=sheet_count,
        row_count=row_count,
        column_count=column_count,
        candidate_count=candidate_count,
        created_at=job.created_at,
    )


@router.get("/imports/{job_id}/sheets", response_model=SheetListView)
def get_import_sheets(
    job_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> SheetListView:
    job = _job_with_sheets(session, context.workspace_id, job_id)
    dataset = job.dataset
    if dataset is None:
        return SheetListView(job_id=job.id, sheets=[])
    path = configured_temp_root() / dataset.storage_key
    return SheetListView(
        job_id=job.id,
        sheets=stored_sheets(list(dataset.sheets), path),
    )


@router.post(
    "/imports/{job_id}/relationship-definitions/detect",
    response_model=RelationshipDefinitionListView,
)
def post_relationship_definitions_detect(
    job_id: UUID,
    body: RelationshipRevisionBody | None = Body(default=None),
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipDefinitionListView:
    revision = None if body is None else body.mapping_revision
    try:
        listed = detect_relationship_definitions(
            session,
            context.workspace_id,
            job_id,
            mapping_revision=revision,
        )
    except (RelationshipDefinitionError, RelationshipDetectionError) as exc:
        raise _definition_error(exc) from exc
    return _definition_list(listed)


@router.post(
    "/imports/{job_id}/relationship-definitions/validate",
    response_model=RelationshipDefinitionListView,
)
def post_relationship_definitions_validate(
    job_id: UUID,
    body: RelationshipRevisionBody | None = Body(default=None),
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipDefinitionListView:
    revision = None if body is None else body.mapping_revision
    try:
        listed = validate_relationship_definitions(
            session,
            context.workspace_id,
            job_id,
            mapping_revision=revision,
        )
    except (RelationshipDefinitionError, RelationshipDetectionError) as exc:
        raise _definition_error(exc) from exc
    return _definition_list(listed)


@router.get(
    "/imports/{job_id}/relationship-definitions",
    response_model=RelationshipDefinitionListView,
)
def get_relationship_definitions(
    job_id: UUID,
    status: str | None = None,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipDefinitionListView:
    try:
        listed = list_relationship_definitions(
            session,
            context.workspace_id,
            job_id,
            status=status,
        )
    except RelationshipDefinitionError as exc:
        raise _definition_error(exc) from exc
    return _definition_list(listed)


@router.post(
    "/imports/{job_id}/relationship-definitions",
    response_model=RelationshipDefinitionView,
)
def post_relationship_definition(
    job_id: UUID,
    body: RelationshipDefinitionCreateBody,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipDefinitionView:
    try:
        document = create_relationship_definition(
            session,
            context.workspace_id,
            job_id,
            _write_from_create(body),
        )
    except (RelationshipDefinitionError, RelationshipDetectionError) as exc:
        raise _definition_error(exc) from exc
    return _definition_view(document)


@router.patch(
    "/imports/{job_id}/relationship-definitions/{definition_id}",
    response_model=RelationshipDefinitionView,
)
def patch_relationship_definition(
    job_id: UUID,
    definition_id: UUID,
    body: RelationshipDefinitionPatchBody,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipDefinitionView:
    try:
        document = update_relationship_definition(
            session,
            context.workspace_id,
            job_id,
            definition_id,
            _write_from_patch(body),
        )
    except (RelationshipDefinitionError, RelationshipDetectionError) as exc:
        raise _definition_error(exc) from exc
    return _definition_view(document)


@router.delete("/imports/{job_id}/relationship-definitions/{definition_id}")
def delete_relationship_definition_route(
    job_id: UUID,
    definition_id: UUID,
    body: RelationshipRevisionBody | None = Body(default=None),
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> Response:
    revision = None if body is None else body.mapping_revision
    try:
        outcome = delete_relationship_definition(
            session,
            context.workspace_id,
            job_id,
            definition_id,
            mapping_revision=revision,
        )
    except (RelationshipDefinitionError, RelationshipDetectionError) as exc:
        raise _definition_error(exc) from exc
    if outcome.deleted or outcome.document is None:
        return Response(status_code=204)
    return Response(
        content=_definition_view(outcome.document).model_dump_json(),
        status_code=200,
        media_type="application/json",
    )


@router.post("/imports/{job_id}/relationships", response_model=RelationshipSummaryView)
def post_import_relationships(
    job_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipSummaryView:
    try:
        resolved = resolve_job(session, context.workspace_id, job_id, configured_temp_root())
    except ResolutionError as exc:
        raise _resolution_error(exc) from exc
    return _summary(resolved)


@router.get("/imports/{job_id}/relationships", response_model=RelationshipSummaryView)
def get_import_relationships(
    job_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipSummaryView:
    try:
        row = load_resolution(session, context.workspace_id, job_id)
    except ResolutionError as exc:
        raise _resolution_error(exc) from exc
    return RelationshipSummaryView(
        job_id=row.job_id,
        mapping_revision=row.mapping_revision,
        mapping_profile_id=row.mapping_profile_id,
        schema_version=row.schema_version.version if row.schema_version is not None else _schema_version(session, row),
        scope=_text(row.scope),
        resolved_count=row.resolved_count,
        missing_count=row.missing_count,
        ambiguous_count=row.ambiguous_count,
        empty_count=row.empty_count,
        target_absent_count=row.target_absent_count,
        blocking_issue_count=row.blocking_count,
        warning_count=row.warning_count,
        ready_for_import=row.blocking_count == 0,
        dependency_order=list(row.dependency_order),
        self_references=list(row.self_references),
        entity_cycles=[list(cycle) for cycle in row.entity_cycles],
        blocked_entities=list(row.blocked_entities),
    )


@router.get("/imports/{job_id}/relationships/links", response_model=RelationshipLinkListView)
def get_import_relationship_links(
    job_id: UUID,
    status: LinkStatus | None = None,
    sheet_name: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipLinkListView:
    try:
        row = load_resolution(session, context.workspace_id, job_id)
    except ResolutionError as exc:
        raise _resolution_error(exc) from exc
    clauses = [
        RelationshipLink.resolution_id == row.id,
        RelationshipLink.workspace_id == context.workspace_id,
    ]
    if status is not None:
        clauses.append(RelationshipLink.status == status)
    if sheet_name is not None:
        clauses.append(RelationshipLink.sheet_name == sheet_name)
    total = session.scalar(select(func.count()).select_from(RelationshipLink).where(*clauses))
    links = session.scalars(
        select(RelationshipLink)
        .where(*clauses)
        .order_by(RelationshipLink.sheet_name, RelationshipLink.source_row, RelationshipLink.canonical_field)
        .limit(limit)
        .offset(offset)
    ).all()
    return RelationshipLinkListView(
        job_id=row.job_id,
        mapping_revision=row.mapping_revision,
        total=int(total or 0),
        limit=limit,
        offset=offset,
        links=[
            RelationshipLinkView(
                sheet_name=link.sheet_name,
                source_row=link.source_row,
                source_field=link.source_field,
                source_entity=link.source_entity,
                source_identifier=link.source_identifier,
                canonical_field=link.canonical_field,
                target_entity=link.target_entity,
                reference_value=link.reference_value,
                normalized_value=link.normalized_value,
                status=_text(link.status),
                target_sheet=link.target_sheet,
                target_source_row=link.target_source_row,
                target_source_identifier=link.target_source_identifier,
                evidence=link.evidence,
            )
            for link in links
        ],
    )


@router.get("/imports/{job_id}/issues", response_model=IssueListView)
def get_import_issues(
    job_id: UUID,
    severity: IssueSeverity | None = None,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> IssueListView:
    job = _job_or_404(session, context.workspace_id, job_id)
    snapshot = session.scalar(
        select(RelationshipResolution).where(
            RelationshipResolution.job_id == job.id,
            RelationshipResolution.workspace_id == context.workspace_id,
            RelationshipResolution.mapping_revision == job.mapping_revision,
        )
    )
    clauses = [ImportIssue.job_id == job.id]
    if snapshot is None:
        clauses.append(ImportIssue.origin == IssueOrigin.INGESTION)
        clauses.append(ImportIssue.resolution_id.is_(None))
    else:
        clauses.append(
            or_(
                ImportIssue.resolution_id == snapshot.id,
                (ImportIssue.origin == IssueOrigin.INGESTION) & ImportIssue.resolution_id.is_(None),
            )
        )
    if severity is not None:
        clauses.append(ImportIssue.severity == severity)
    rows = session.scalars(
        select(ImportIssue)
        .where(*clauses)
        .order_by(
            ImportIssue.sheet_name.asc().nullsfirst(),
            ImportIssue.source_row.asc().nullsfirst(),
            ImportIssue.field_name.asc().nullsfirst(),
            ImportIssue.code,
        )
    ).all()
    return IssueListView(
        job_id=job.id,
        mapping_revision=None if snapshot is None else snapshot.mapping_revision,
        issues=[
            IssueView(
                severity=_text(issue.severity),
                sheet_name=issue.sheet_name,
                source_row=issue.source_row,
                field_name=issue.field_name,
                code=issue.code,
                target_entity=issue.target_entity,
                target_identifier=issue.target_identifier,
                message=issue.message,
                blocks_commit=_text(issue.severity) == IssueSeverity.ERROR.value,
                origin=_text(issue.origin),
            )
            for issue in rows
        ],
    )


@router.post("/imports/{job_id}/preview", response_model=PreviewSummaryView)
def post_import_preview(
    job_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> PreviewSummaryView:
    try:
        summary = generate_preview(
            session,
            context.workspace_id,
            job_id,
            configured_temp_root(),
        )
    except PreviewError as exc:
        raise _resolution_error(exc) from exc
    return _preview_summary(summary)


@router.get("/imports/{job_id}/preview", response_model=PreviewPageView)
def get_import_preview(
    job_id: UUID,
    sheet_name: str | None = None,
    outcome: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> PreviewPageView:
    try:
        page = get_preview(
            session,
            context.workspace_id,
            job_id,
            sheet_name=sheet_name,
            outcome=outcome,
            limit=limit,
            offset=offset,
        )
    except PreviewError as exc:
        raise _resolution_error(exc) from exc
    summary = _preview_summary(page.summary)
    return PreviewPageView(
        **summary.model_dump(),
        total=page.total,
        limit=limit,
        offset=offset,
        rows=[
            PreviewRowView(
                sheet_name=row.sheet_name,
                source_row=row.source_row,
                entity_type=row.entity_type,
                source_identifier=row.source_identifier,
                proposed_action=_text(row.proposed_action),
                row_outcome=_text(row.row_outcome),
                fields=[PreviewFieldView(**field) for field in row.fields],
            )
            for row in page.rows
        ],
    )


@router.post("/imports/{job_id}/commit", response_model=CommitSummaryView)
def post_import_commit(
    job_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> CommitSummaryView:
    try:
        summary = commit_preview(
            session,
            context.workspace_id,
            job_id,
            configured_temp_root(),
        )
    except CommitError as exc:
        raise _resolution_error(exc) from exc
    return _commit_summary(summary)


@router.get("/imports/{job_id}/commit", response_model=CommitSummaryView)
def get_import_commit(
    job_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> CommitSummaryView:
    try:
        summary = load_commit(session, context.workspace_id, job_id)
    except CommitError as exc:
        raise _resolution_error(exc) from exc
    return _commit_summary(summary)


def _preview_summary(summary) -> PreviewSummaryView:
    return PreviewSummaryView(
        job_id=summary.job_id,
        mapping_revision=summary.mapping_revision,
        resolution_id=summary.resolution_id,
        schema_version=summary.schema_version,
        source_sha256=summary.source_sha256,
        content_hash=summary.content_hash,
        insert_count=summary.insert_count,
        reject_count=summary.reject_count,
        update_count=summary.update_count,
        unchanged_count=summary.unchanged_count,
        blocking_count=summary.blocking_count,
        warning_count=summary.warning_count,
        ready_to_commit=summary.ready_to_commit,
        skipped_sheets=list(summary.skipped_sheets),
        entities=[
            EntityCount(entity_type=entity, count=count) for entity, count in summary.entity_counts
        ],
    )


def _commit_summary(summary) -> CommitSummaryView:
    return CommitSummaryView(
        job_id=summary.job_id,
        status=summary.status,
        mapping_revision=summary.mapping_revision,
        schema_version=summary.schema_version,
        inserted_count=summary.inserted_count,
        entities=[
            EntityCount(entity_type=entity, count=count) for entity, count in summary.entity_counts
        ],
        warning_count=summary.warning_count,
        skipped_sheets=list(summary.skipped_sheets),
        imported_at=summary.imported_at,
    )


def _summary(resolved) -> RelationshipSummaryView:
    return RelationshipSummaryView(
        job_id=resolved.job_id,
        mapping_revision=resolved.mapping_revision,
        mapping_profile_id=resolved.mapping_profile_id,
        schema_version=resolved.schema_version,
        scope=resolved.scope,
        resolved_count=resolved.resolved_count,
        missing_count=resolved.missing_count,
        ambiguous_count=resolved.ambiguous_count,
        empty_count=resolved.empty_count,
        target_absent_count=resolved.target_absent_count,
        blocking_issue_count=resolved.blocking_count,
        warning_count=resolved.warning_count,
        ready_for_import=resolved.blocking_count == 0,
        dependency_order=list(resolved.dependency_order),
        self_references=list(resolved.self_references),
        entity_cycles=[list(cycle) for cycle in resolved.entity_cycles],
        blocked_entities=list(resolved.blocked_entities),
    )


def _schema_version(session: Session, row) -> str:
    from relay.models import SchemaVersion

    version = session.get(SchemaVersion, row.schema_version_id)
    return "" if version is None else version.version


def _resolution_error(error: ResolutionError) -> APIError:
    return APIError(error.status_code, error.code, error.message)


def _definition_error(error: RelationshipDefinitionError | RelationshipDetectionError) -> APIError:
    return APIError(error.status_code, error.code, error.message)


def _write_from_create(body: RelationshipDefinitionCreateBody) -> DefinitionWrite:
    return DefinitionWrite(
        mapping_revision=body.mapping_revision,
        source_entity=body.source_entity,
        source_field=body.source_field,
        target_entity=body.target_entity,
        target_field=body.target_field,
        cardinality=body.cardinality,
        junction_entity=body.junction_entity,
        present=frozenset(body.model_fields_set),
    )


def _write_from_patch(body: RelationshipDefinitionPatchBody) -> DefinitionWrite:
    return DefinitionWrite(
        mapping_revision=body.mapping_revision,
        source_entity=body.source_entity,
        source_field=body.source_field,
        target_entity=body.target_entity,
        target_field=body.target_field,
        cardinality=body.cardinality,
        status=body.status,
        junction_entity=body.junction_entity,
        present=frozenset(body.model_fields_set),
    )


def _definition_list(listed: DefinitionListDocument) -> RelationshipDefinitionListView:
    return RelationshipDefinitionListView(
        job_id=listed.job_id,
        mapping_revision=listed.mapping_revision,
        schema_version=listed.schema_version,
        entity_order=list(listed.entity_order),
        detected=listed.detected,
        definitions=[_definition_view(document) for document in listed.definitions],
    )


def _definition_view(document: DefinitionDocument) -> RelationshipDefinitionView:
    row = document.row
    return RelationshipDefinitionView(
        id=row.id,
        role=_text(row.role),
        source_entity=row.source_entity,
        source_field=row.source_field,
        target_entity=row.target_entity,
        target_field=row.target_field,
        cardinality=_text(row.cardinality),
        fk_entity=row.fk_entity,
        fk_field=row.fk_field,
        referenced_entity=row.referenced_entity,
        referenced_field=row.referenced_field,
        dangling=_text(row.dangling),
        status=_text(row.status),
        origin=_text(row.origin),
        review_required=row.review_required,
        user_modified=row.user_modified,
        confirmed_by=None if row.confirmed_by is None else _text(row.confirmed_by),
        junction_entity=row.junction_entity,
        parent_definition_id=row.parent_definition_id,
        leg_definition_ids=list(document.leg_definition_ids),
        evidence=dict(row.evidence or {}),
        validation=dict(row.validation or {}),
    )


def _job_or_404(session: Session, workspace_id: UUID, job_id: UUID) -> ImportJob:
    job = session.get(ImportJob, job_id)
    if job is None or job.workspace_id != workspace_id:
        raise APIError(404, "import_not_found", "Import job does not exist.")
    return job


def _job_with_sheets(session: Session, workspace_id: UUID, job_id: UUID) -> ImportJob:
    job = session.scalars(
        select(ImportJob)
        .where(ImportJob.id == job_id, ImportJob.workspace_id == workspace_id)
        .options(
            selectinload(ImportJob.dataset)
            .selectinload(UploadedDataset.sheets)
            .selectinload(DatasetSheet.column_profiles),
            selectinload(ImportJob.dataset)
            .selectinload(UploadedDataset.sheets)
            .selectinload(DatasetSheet.outgoing_candidates)
            .selectinload(ColumnRelationshipCandidate.right_sheet),
        )
    ).one_or_none()
    if job is None:
        raise APIError(404, "import_not_found", "Import job does not exist.")
    return job


def _counts(session: Session, job_id: UUID) -> tuple[int, int, int, int]:
    dataset_id = session.scalar(select(UploadedDataset.id).where(UploadedDataset.job_id == job_id))
    if dataset_id is None:
        return 0, 0, 0, 0
    sheet_count, row_count, column_count = session.execute(
        select(
            func.count(DatasetSheet.id),
            func.coalesce(func.sum(DatasetSheet.row_count), 0),
            func.coalesce(func.sum(DatasetSheet.column_count), 0),
        ).where(DatasetSheet.dataset_id == dataset_id)
    ).one()
    candidate_count = session.scalar(
        select(func.count())
        .select_from(ColumnRelationshipCandidate)
        .where(
            ColumnRelationshipCandidate.left_sheet_id.in_(
                select(DatasetSheet.id).where(DatasetSheet.dataset_id == dataset_id)
            )
        )
    )
    return (
        int(sheet_count),
        int(row_count or 0),
        int(column_count or 0),
        int(candidate_count or 0),
    )


def _text(value: object) -> str:
    return value.value if hasattr(value, "value") else str(value)


def _confirmation_error(error: ConfirmationError) -> APIError:
    return APIError(error.status_code, error.code, error.message)


def _assist_error(error: AssistError) -> APIError:
    return APIError(error.status_code, error.code, str(error))


def _assist_view(result: AssistResult) -> MappingAssistView:
    latest = result.latest_attempt
    return MappingAssistView(
        job_id=result.job_id,
        run_id=result.run_id,
        attempt_number=result.attempt_number,
        status=result.status,
        current=result.current,
        failure_code=result.failure_code,
        context_sha256=result.context_sha256,
        schema_version=result.schema_version,
        structural_fingerprint=result.structural_fingerprint,
        saved_profile_id=result.saved_profile_id,
        saved_profile_version=result.saved_profile_version,
        provider=result.provider,
        model=result.model,
        prompt_version=result.prompt_version,
        reused=result.reused,
        latest_attempt=None
        if latest is None
        else MappingAssistLatestAttemptView(
            attempt_number=latest.attempt_number,
            status=latest.status,
            failure_code=latest.failure_code,
        ),
        suggestions=[
            MappingAssistSuggestionView(
                sheet_name=suggestion.sheet_name,
                source_field=suggestion.source_field,
                canonical_entity=suggestion.canonical_entity,
                canonical_field=suggestion.canonical_field,
                suggestion_kind=suggestion.suggestion_kind,
                disposition=suggestion.disposition,
                confidence=suggestion.relay_rank,
                model_confidence=suggestion.model_confidence,
                review_required=suggestion.review_required,
                current=suggestion.current,
                alternatives=[
                    MappingAssistAlternativeView(
                        canonical_field=str(item["canonical_field"]),
                        reason=str(item["reason"]),
                    )
                    for item in suggestion.alternatives
                ],
                origin="llm" if suggestion.disposition == "map" and suggestion.current else None,
            )
            for suggestion in result.suggestions
        ],
    )
