"""Structured dataset routes. Every query uses the server workspace context."""

from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from sqlalchemy.orm import Session

from relay.api.deps import (
    get_session,
    get_structured_query_explainer,
    get_structured_query_planner,
)
from relay.api.errors import APIError
from relay.api.workspace_context import WorkspaceContext, require_workspace
from relay.core.config import get_settings
from relay.ingestion.storage import configured_temp_root
from relay.schemas.structured import (
    ColumnCorrectionBody,
    ColumnCorrectionView,
    ColumnView,
    CurrencyMetadataBody,
    CurrencyMetadataView,
    HeadcountSourceBody,
    HeadcountSourceView,
    ReportingCurrencyBody,
    ReportingCurrencyView,
    FxCoverageView,
    FxPolicyBody,
    DatasetDetailView,
    DatasetListView,
    DatasetSummaryView,
    IssueItemView,
    IssueListView,
    ProfileView,
    RecordPageView,
    RecordView,
    RoleOptionView,
    SchemaView,
    TableListView,
    TableSchemaView,
    VersionView,
)
from relay.schemas.structured_query import (
    CatalogRelationshipView,
    DatasetStatusView,
    StructuredQueryRequest,
    StructuredQueryResponse,
    WorkspaceCatalogView,
)
from relay.structured.errors import StructuredError
from relay.structured.governance import (
    currency_status_for_version,
    get_reporting_currency,
    resolve_headcount_source,
    set_currency_metadata,
    set_fx_policy,
    set_headcount_source,
    set_reporting_currency,
)
from relay.structured.pipeline import (
    column_view_parts,
    correct_column,
    delete_dataset,
    get_dataset,
    list_columns,
    list_datasets,
    list_issues,
    list_tables,
    list_versions,
    preview_records,
    resolve_version,
    table_view_parts,
    upload_dataset,
    upload_version,
)
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.query.llm import StructuredAnswerExplainer, StructuredQueryPlanner
from relay.structured.query.service import answer_structured_question
from relay.structured.semantics import ROLES

router = APIRouter(tags=["datasets"])


@router.get("/datasets", response_model=DatasetListView)
def get_datasets(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> DatasetListView:
    rows = list_datasets(session, context.workspace_id)
    return DatasetListView(datasets=[_summary(dataset, version) for dataset, version in rows])


@router.post("/datasets", response_model=DatasetSummaryView, status_code=201)
def post_dataset(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
    file: UploadFile = File(...),
) -> DatasetSummaryView:
    payload = file.file.read(get_settings().upload_max_bytes + 1)
    try:
        dataset, version = upload_dataset(
            session,
            context.workspace_id,
            file.filename or "",
            payload,
            max_bytes=get_settings().upload_max_bytes,
            temp_root=configured_temp_root(),
        )
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return _summary(dataset, version)


@router.get("/datasets/catalog", response_model=WorkspaceCatalogView)
def get_datasets_catalog(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> WorkspaceCatalogView:
    catalog = load_workspace_catalog(session, context.workspace_id)
    return WorkspaceCatalogView(
        dataset_counts=catalog.status_counts(),
        dataset_statuses=[
            DatasetStatusView(
                dataset_id=entry.dataset_id,
                dataset_name=entry.dataset_name,
                availability=entry.availability,
                version_id=entry.version_id,
                version_number=entry.version_number,
                previous_version_id=entry.previous_version_id,
                filename=entry.filename,
                status=entry.status,
                error_detail=entry.error_detail,
                error_count=entry.error_count,
                warning_count=entry.warning_count,
                reason=entry.reason,
            )
            for entry in catalog.dataset_statuses
        ],
        queryable_table_count=len(catalog.tables),
        relationships=[
            CatalogRelationshipView(
                id=rel.id,
                left_table_id=rel.left_table_id,
                left_table_name=rel.left_table_name,
                left_column_id=rel.left_column_id,
                left_column_name=rel.left_column_name,
                right_dataset_id=rel.right_dataset_id,
                right_table_id=rel.right_table_id,
                right_table_name=rel.right_table_name,
                right_column_id=rel.right_column_id,
                right_column_name=rel.right_column_name,
                semantic_role=rel.semantic_role,
                cardinality=rel.cardinality,
                safe_for_aggregation=rel.safe_for_aggregation,
            )
            for rel in catalog.relationships
        ],
    )


@router.post("/datasets/query", response_model=StructuredQueryResponse)
def post_datasets_query(
    body: StructuredQueryRequest,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
    planner: StructuredQueryPlanner | None = Depends(get_structured_query_planner),
    explainer: StructuredAnswerExplainer | None = Depends(get_structured_query_explainer),
) -> StructuredQueryResponse:
    try:
        return answer_structured_question(
            session,
            context.workspace_id,
            body.question,
            dataset_ids=tuple(body.dataset_ids) if body.dataset_ids else None,
            date_order=body.date_order,
            planner=planner,
            explainer=explainer,
        )
    except StructuredError as exc:
        raise _api_error(exc) from exc


@router.get("/datasets/headcount-source", response_model=HeadcountSourceView)
def get_headcount_source(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> HeadcountSourceView:
    resolved = resolve_headcount_source(session, context.workspace_id)
    return HeadcountSourceView(
        status=resolved.status,
        dataset_id=resolved.dataset_id,
        dataset_name=resolved.dataset_name,
        reason=resolved.reason,
    )


@router.put("/datasets/headcount-source", response_model=HeadcountSourceView)
def put_headcount_source(
    body: HeadcountSourceBody,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> HeadcountSourceView:
    try:
        resolved = set_headcount_source(session, context.workspace_id, body.dataset_id)
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return HeadcountSourceView(
        status=resolved.status,
        dataset_id=resolved.dataset_id,
        dataset_name=resolved.dataset_name,
        reason=resolved.reason,
    )


@router.get("/datasets/reporting-currency", response_model=ReportingCurrencyView)
def get_reporting_currency_route(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> ReportingCurrencyView:
    resolved = get_reporting_currency(session, context.workspace_id)
    return ReportingCurrencyView(status=resolved.status, currency_code=resolved.currency_code)


@router.put("/datasets/reporting-currency", response_model=ReportingCurrencyView)
def put_reporting_currency_route(
    body: ReportingCurrencyBody,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> ReportingCurrencyView:
    try:
        resolved = set_reporting_currency(session, context.workspace_id, body.currency_code)
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return ReportingCurrencyView(status=resolved.status, currency_code=resolved.currency_code)


@router.get("/datasets/fx-coverage", response_model=FxCoverageView)
def get_fx_coverage_route(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> FxCoverageView:
    from relay.fx.status import coverage_snapshot
    from relay.structured.governance import fx_policy_for_workspace

    from relay.fx.valuation import TRIANGULATION_REQUIREMENTS, TRIANGULATION_STATUS, allowed_valuation_purposes

    policy = fx_policy_for_workspace(session, context.workspace_id)
    payload = coverage_snapshot(session)
    payload["preferred_provider"] = policy.preferred_provider
    payload["allow_fallback"] = policy.allow_fallback
    payload["policy_origin"] = policy.origin
    payload["default_valuation_purpose"] = policy.default_purpose
    payload["allowed_rate_types"] = sorted(policy.allowed_rate_types)
    payload["allowed_valuation_purposes"] = list(allowed_valuation_purposes(policy.as_rate_policy()))
    payload["allow_triangulation"] = policy.allow_triangulation
    payload["triangulation_status"] = TRIANGULATION_STATUS
    payload["triangulation_requirements"] = list(TRIANGULATION_REQUIREMENTS)
    payload["allow_indicative"] = policy.allow_indicative
    payload["accounting_configured"] = policy.accounting_configured
    payload["settlement_configured"] = policy.settlement_configured
    return FxCoverageView.model_validate(payload)


@router.put("/datasets/fx-policy", response_model=FxCoverageView)
def put_fx_policy_route(
    body: FxPolicyBody,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> FxCoverageView:
    try:
        set_fx_policy(
            session,
            context.workspace_id,
            body.preferred_provider,
            body.allow_fallback,
            default_purpose=body.default_valuation_purpose,
            allowed_rate_types=body.allowed_rate_types,
            allow_triangulation=body.allow_triangulation,
            allow_indicative=body.allow_indicative,
            accounting_configured=body.accounting_configured,
            settlement_configured=body.settlement_configured,
        )
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return get_fx_coverage_route(context, session)


@router.get("/datasets/{dataset_id}/currency-metadata", response_model=CurrencyMetadataView)
def get_currency_metadata_route(
    dataset_id: UUID,
    version_id: UUID | None = None,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> CurrencyMetadataView:
    try:
        version = resolve_version(session, context.workspace_id, dataset_id, version_id)
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return CurrencyMetadataView.model_validate(
        currency_status_for_version(session, context.workspace_id, dataset_id, version)
    )


@router.put("/datasets/{dataset_id}/currency-metadata", response_model=CurrencyMetadataView)
def put_currency_metadata_route(
    dataset_id: UUID,
    body: CurrencyMetadataBody,
    version_id: UUID | None = None,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> CurrencyMetadataView:
    try:
        version = resolve_version(session, context.workspace_id, dataset_id, version_id)
        set_currency_metadata(
            session,
            context.workspace_id,
            dataset_id,
            version,
            currency_code=body.currency_code,
            source_reference=body.source_reference,
            supplied_by=body.supplied_by,
        )
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return CurrencyMetadataView.model_validate(
        currency_status_for_version(session, context.workspace_id, dataset_id, version)
    )


@router.get("/datasets/{dataset_id}", response_model=DatasetDetailView)
def get_dataset_route(
    dataset_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> DatasetDetailView:
    try:
        dataset = get_dataset(session, context.workspace_id, dataset_id)
        versions = list_versions(session, context.workspace_id, dataset_id)
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return DatasetDetailView(
        id=dataset.id,
        name=dataset.name,
        created_at=dataset.created_at,
        updated_at=dataset.updated_at,
        versions=[_version(version) for version in versions],
    )


@router.post("/datasets/{dataset_id}/versions", response_model=DatasetSummaryView, status_code=201)
def post_dataset_version(
    dataset_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
    file: UploadFile = File(...),
) -> DatasetSummaryView:
    payload = file.file.read(get_settings().upload_max_bytes + 1)
    try:
        dataset, version = upload_version(
            session,
            context.workspace_id,
            dataset_id,
            file.filename or "",
            payload,
            max_bytes=get_settings().upload_max_bytes,
            temp_root=configured_temp_root(),
        )
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return _summary(dataset, version)


@router.get("/datasets/{dataset_id}/tables", response_model=TableListView)
def get_dataset_tables(
    dataset_id: UUID,
    version_id: UUID | None = None,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> TableListView:
    try:
        version = resolve_version(session, context.workspace_id, dataset_id, version_id)
        tables = list_tables(session, context.workspace_id, version)
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return TableListView(
        dataset_id=dataset_id,
        version_id=version.id,
        tables=[table_view_parts(table) for table in tables],
    )


@router.get("/datasets/{dataset_id}/schema", response_model=SchemaView)
def get_dataset_schema(
    dataset_id: UUID,
    version_id: UUID | None = None,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> SchemaView:
    try:
        version = resolve_version(session, context.workspace_id, dataset_id, version_id)
        tables = _schema_tables(session, context.workspace_id, version)
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return SchemaView(
        dataset_id=dataset_id,
        version_id=version.id,
        roles=[RoleOptionView(name=role.name, label=role.label) for role in ROLES],
        tables=tables,
    )


@router.get("/datasets/{dataset_id}/profile", response_model=ProfileView)
def get_dataset_profile(
    dataset_id: UUID,
    version_id: UUID | None = None,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> ProfileView:
    try:
        version = resolve_version(session, context.workspace_id, dataset_id, version_id)
        tables = _schema_tables(session, context.workspace_id, version)
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return ProfileView(
        dataset_id=dataset_id,
        version_id=version.id,
        filename=version.filename,
        file_type=version.file_type,
        status=version.status,
        sheet_count=version.sheet_count,
        row_count=version.row_count,
        column_count=version.column_count,
        tables=tables,
    )


@router.get("/datasets/{dataset_id}/records", response_model=RecordPageView)
def get_dataset_records(
    dataset_id: UUID,
    version_id: UUID | None = None,
    table_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RecordPageView:
    try:
        version = resolve_version(session, context.workspace_id, dataset_id, version_id)
        table, columns, records = preview_records(
            session,
            context.workspace_id,
            version,
            table_id,
            limit=limit,
            offset=offset,
        )
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return RecordPageView(
        dataset_id=dataset_id,
        version_id=version.id,
        table_id=table.id,
        table_name=table.name,
        total=table.row_count,
        limit=limit,
        offset=offset,
        columns=[column.source_name for column in columns],
        rows=[
            RecordView(
                row_index=record.row_index,
                source_row=record.row_index + 2,
                values=["" if value is None else str(value) for value in record.source_values],
            )
            for record in records
        ],
    )


@router.get("/datasets/{dataset_id}/issues", response_model=IssueListView)
def get_dataset_issues(
    dataset_id: UUID,
    version_id: UUID | None = None,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> IssueListView:
    try:
        version = resolve_version(session, context.workspace_id, dataset_id, version_id)
        tables = {table.id: table for table in list_tables(session, context.workspace_id, version)}
        columns = {
            column.id: column
            for table in tables.values()
            for column in list_columns(session, context.workspace_id, table)
        }
        issues = list_issues(session, context.workspace_id, version)
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return IssueListView(
        dataset_id=dataset_id,
        version_id=version.id,
        issues=[_issue(issue, tables, columns) for issue in issues],
    )


@router.patch("/datasets/{dataset_id}/columns/{column_id}", response_model=ColumnCorrectionView)
def patch_dataset_column(
    dataset_id: UUID,
    column_id: UUID,
    body: ColumnCorrectionBody,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> ColumnCorrectionView:
    try:
        column, version = correct_column(
            session,
            context.workspace_id,
            dataset_id,
            column_id,
            body.semantic_role,
            reason=body.reason,
        )
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return ColumnCorrectionView(
        column=ColumnView.model_validate(column_view_parts(column)),
        status=version.status,
        error_count=version.error_count,
        warning_count=version.warning_count,
    )


@router.delete("/datasets/{dataset_id}", status_code=204)
def delete_dataset_route(
    dataset_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> Response:
    try:
        delete_dataset(
            session,
            context.workspace_id,
            dataset_id,
            temp_root=configured_temp_root(),
        )
    except StructuredError as exc:
        raise _api_error(exc) from exc
    return Response(status_code=204)


def _schema_tables(session: Session, workspace_id, version) -> list[TableSchemaView]:
    tables: list[TableSchemaView] = []
    for table in list_tables(session, workspace_id, version):
        columns = [
            ColumnView.model_validate(column_view_parts(column))
            for column in list_columns(session, workspace_id, table)
        ]
        tables.append(TableSchemaView.model_validate({**table_view_parts(table), "columns": columns}))
    return tables


def _summary(dataset, version) -> DatasetSummaryView:
    return DatasetSummaryView(
        id=dataset.id,
        name=dataset.name,
        status=version.status,
        filename=version.filename,
        file_type=version.file_type,
        file_size=version.file_size,
        version_id=version.id,
        version_number=version.version_number,
        sheet_count=version.sheet_count,
        row_count=version.row_count,
        column_count=version.column_count,
        error_count=version.error_count,
        warning_count=version.warning_count,
        error_detail=version.error_detail,
        uploaded_at=version.uploaded_at,
    )


def _version(version) -> VersionView:
    return VersionView(
        id=version.id,
        version_number=version.version_number,
        filename=version.filename,
        file_type=version.file_type,
        content_type=version.content_type,
        file_size=version.file_size,
        checksum=version.checksum,
        status=version.status,
        is_current=version.is_current,
        sheet_count=version.sheet_count,
        row_count=version.row_count,
        column_count=version.column_count,
        error_count=version.error_count,
        warning_count=version.warning_count,
        error_detail=version.error_detail,
        uploaded_at=version.uploaded_at,
    )


def _issue(issue, tables, columns) -> IssueItemView:
    table = tables.get(issue.table_id)
    column = columns.get(issue.column_id)
    return IssueItemView(
        id=issue.id,
        severity=issue.severity,
        code=issue.code,
        message=issue.message,
        table_id=issue.table_id,
        table_name=None if table is None else table.name,
        column_id=issue.column_id,
        column_name=None if column is None else column.source_name,
        row_index=issue.row_index,
        source_row=None if issue.row_index is None else issue.row_index + 2,
        source_value=issue.source_value,
    )


def _api_error(exc: StructuredError) -> APIError:
    if exc.status_code == 413 or exc.code == "too_large":
        return APIError(413, exc.code, exc.message)
    if exc.status_code == 404 or exc.code.endswith("_not_found"):
        return APIError(404, exc.code, exc.message)
    if exc.status_code is not None:
        return APIError(exc.status_code, exc.code, exc.message)
    return APIError(400, exc.code, exc.message)
