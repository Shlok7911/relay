"""Load workspace-scoped structured catalog from PostgreSQL.

Only current versions (``is_current = True``) are considered for each dataset.
Failed, processing, and empty current versions are excluded from querying and
reported explicitly—Relay never silently falls back to an earlier version.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from relay.models.enums import StructuredDatasetStatus
from relay.models.structured import (
    DatasetCurrencyMetadata,
    StructuredColumn,
    StructuredDataset,
    StructuredDatasetVersion,
    StructuredIssue,
    StructuredTable,
)
from relay.structured.query.catalog import (
    CatalogColumn,
    CatalogTable,
    DatasetAvailability,
    DatasetStatusEntry,
    WorkspaceCatalog,
    dataset_status_reason,
)
from relay.structured.semantics import role_label

_PROCESSING_STATUSES = frozenset(
    {
        StructuredDatasetStatus.PROCESSING.value,
        StructuredDatasetStatus.PROFILING.value,
        StructuredDatasetStatus.VALIDATING.value,
    }
)


def load_workspace_catalog(
    session: Session,
    workspace_id: UUID,
    *,
    dataset_ids: tuple[UUID, ...] | None = None,
) -> WorkspaceCatalog:
    stmt = (
        select(StructuredDataset, StructuredDatasetVersion)
        .join(
            StructuredDatasetVersion,
            (StructuredDatasetVersion.dataset_id == StructuredDataset.id)
            & (StructuredDatasetVersion.workspace_id == StructuredDataset.workspace_id)
            & (StructuredDatasetVersion.is_current.is_(True)),
        )
        .where(StructuredDataset.workspace_id == workspace_id)
        .order_by(StructuredDataset.updated_at.desc(), StructuredDataset.id.desc())
    )
    if dataset_ids:
        stmt = stmt.where(StructuredDataset.id.in_(dataset_ids))
    dataset_rows = session.execute(stmt).all()
    if not dataset_rows:
        return WorkspaceCatalog()

    ready_version_ids = [
        version.id
        for _dataset, version in dataset_rows
        if version.status == StructuredDatasetStatus.READY.value
    ]

    tables_by_version: dict[UUID, list[StructuredTable]] = {}
    columns_by_table: dict[UUID, list[StructuredColumn]] = {}
    table_issue_codes: dict[UUID, set[str]] = {}
    column_issue_codes: dict[UUID, set[str]] = {}

    if ready_version_ids:
        tables = session.scalars(
            select(StructuredTable)
            .where(
                StructuredTable.workspace_id == workspace_id,
                StructuredTable.version_id.in_(ready_version_ids),
            )
            .order_by(StructuredTable.position.asc())
        ).all()
        for table in tables:
            tables_by_version.setdefault(table.version_id, []).append(table)

        queryable_table_ids = [
            table.id
            for table in tables
            if not table.is_empty and table.row_count > 0 and table.column_count > 0
        ]
        if queryable_table_ids:
            columns = session.scalars(
                select(StructuredColumn)
                .where(
                    StructuredColumn.workspace_id == workspace_id,
                    StructuredColumn.table_id.in_(queryable_table_ids),
                )
                .order_by(StructuredColumn.ordinal.asc())
            ).all()
            for column in columns:
                columns_by_table.setdefault(column.table_id, []).append(column)

            issues = session.scalars(
                select(StructuredIssue).where(
                    StructuredIssue.workspace_id == workspace_id,
                    StructuredIssue.version_id.in_(ready_version_ids),
                )
            ).all()
            for issue in issues:
                if issue.table_id is not None:
                    table_issue_codes.setdefault(issue.table_id, set()).add(issue.code)
                if issue.column_id is not None:
                    column_issue_codes.setdefault(issue.column_id, set()).add(issue.code)

    currency_by_version: dict[UUID, DatasetCurrencyMetadata] = {}
    if ready_version_ids:
        for meta in session.scalars(
            select(DatasetCurrencyMetadata).where(
                DatasetCurrencyMetadata.workspace_id == workspace_id,
                DatasetCurrencyMetadata.version_id.in_(ready_version_ids),
            )
        ).all():
            currency_by_version[meta.version_id] = meta

    catalog_tables: list[CatalogTable] = []
    statuses: list[DatasetStatusEntry] = []

    for dataset, version in dataset_rows:
        if version.status in _PROCESSING_STATUSES:
            availability: DatasetAvailability = "processing"
        elif version.status == StructuredDatasetStatus.FAILED.value:
            availability = "failed"
        elif version.status == StructuredDatasetStatus.READY.value:
            non_empty = [
                table
                for table in tables_by_version.get(version.id, [])
                if not table.is_empty and table.row_count > 0 and table.column_count > 0
            ]
            if not non_empty:
                availability = "empty"
            else:
                availability = "queryable"
                for table in non_empty:
                    table_codes = table_issue_codes.get(table.id, set())
                    built_cols = tuple(
                        _to_catalog_column(
                            column,
                            column_issue_codes.get(column.id, set()),
                            table_has_formulas="formula_not_evaluated" in table_codes,
                        )
                        for column in columns_by_table.get(table.id, [])
                    )
                    if not built_cols:
                        continue
                    catalog_tables.append(
                        CatalogTable(
                            id=table.id,
                            dataset_id=dataset.id,
                            dataset_name=dataset.name,
                            version_id=version.id,
                            version_number=version.version_number,
                            filename=version.filename,
                            name=table.name,
                            position=table.position,
                            row_count=table.row_count,
                            column_count=table.column_count,
                            blank_row_count=table.blank_row_count,
                            suggested_domain=table.suggested_domain,
                            domain_confidence=(
                                None if table.domain_confidence is None else float(table.domain_confidence)
                            ),
                            columns=built_cols,
                            has_formulas="formula_not_evaluated" in table_codes,
                            warning_codes=tuple(sorted(table_codes)),
                            dataset_currency_code=(
                                currency_by_version[version.id].currency_code
                                if version.id in currency_by_version
                                else None
                            ),
                            dataset_currency_provenance=(
                                currency_by_version[version.id].provenance_type
                                if version.id in currency_by_version
                                else None
                            ),
                        )
                    )
        else:
            availability = "failed"

        statuses.append(
            DatasetStatusEntry(
                dataset_id=dataset.id,
                dataset_name=dataset.name,
                availability=availability,
                version_id=version.id,
                version_number=version.version_number,
                previous_version_id=version.previous_version_id,
                filename=version.filename,
                status=version.status,
                error_detail=version.error_detail,
                error_count=version.error_count,
                warning_count=version.warning_count,
                reason=dataset_status_reason(
                    dataset_name=dataset.name,
                    availability=availability,
                    version_number=version.version_number,
                    previous_version_id=version.previous_version_id,
                    status=version.status,
                    error_detail=version.error_detail,
                    error_count=version.error_count,
                ),
            )
        )

    tables_tuple = tuple(catalog_tables)
    from relay.structured.relationships.store import approved_catalog_relationships

    relationships = approved_catalog_relationships(session, workspace_id, tables_tuple)
    return WorkspaceCatalog(
        tables=tables_tuple,
        relationships=relationships,
        dataset_statuses=tuple(statuses),
    )


def _to_catalog_column(
    column: StructuredColumn,
    issue_codes: set[str],
    *,
    table_has_formulas: bool,
) -> CatalogColumn:
    samples = tuple(str(item) for item in (column.sample_values or []) if item is not None)
    sample_has_formula = any(item.strip().startswith("=") for item in samples)
    return CatalogColumn(
        id=column.id,
        table_id=column.table_id,
        ordinal=column.ordinal,
        source_name=column.source_name,
        inferred_type=column.inferred_type,
        semantic_role=column.semantic_role,
        semantic_label=role_label(column.semantic_role),
        semantic_confidence=None if column.semantic_confidence is None else float(column.semantic_confidence),
        semantic_origin=column.semantic_origin,
        validation_status=column.validation_status,
        null_count=column.null_count,
        distinct_count=column.distinct_count,
        duplicate_count=column.duplicate_count,
        sample_values=samples,
        min_value=column.min_value,
        max_value=column.max_value,
        has_ambiguous_dates="ambiguous_date_format" in issue_codes,
        has_inconsistent_currency="inconsistent_currency" in issue_codes,
        has_formulas=sample_has_formula or ("formula_not_evaluated" in issue_codes),
    )
