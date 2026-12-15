"""Workspace-scoped metadata for routing. No document text and no data rows."""

from uuid import UUID

from sqlalchemy.orm import Session

from relay.assistant.schemas import (
    ApprovedRelationshipRef,
    DocumentKnowledgeRef,
    RoutingCatalog,
    RoutingColumnRef,
    RoutingTableRef,
    StructuredDatasetRef,
)
from relay.knowledge.pipeline import list_documents
from relay.structured.query.catalog_loader import load_workspace_catalog


def load_routing_catalog(session: Session, workspace_id: UUID) -> RoutingCatalog:
    documents = tuple(
        DocumentKnowledgeRef(
            document_id=document.id,
            filename=document.filename,
            status=document.status,
            content_type=document.content_type,
            chunk_count=chunk_count,
        )
        for document, chunk_count in list_documents(session, workspace_id)
    )
    structured = load_workspace_catalog(session, workspace_id)
    tables_by_dataset: dict[UUID, list[RoutingTableRef]] = {}
    domains_by_dataset: dict[UUID, list[str]] = {}
    for table in structured.tables:
        tables_by_dataset.setdefault(table.dataset_id, []).append(
            RoutingTableRef(
                table_id=table.id,
                table_name=table.name,
                columns=tuple(
                    RoutingColumnRef(
                        source_name=column.source_name,
                        inferred_type=column.inferred_type,
                        semantic_role=column.semantic_role,
                    )
                    for column in table.columns
                ),
            )
        )
        if table.suggested_domain:
            domains = domains_by_dataset.setdefault(table.dataset_id, [])
            if table.suggested_domain not in domains:
                domains.append(table.suggested_domain)

    datasets = tuple(
        StructuredDatasetRef(
            dataset_id=entry.dataset_id,
            dataset_name=entry.dataset_name,
            availability=entry.availability,
            version_id=entry.version_id,
            version_number=entry.version_number,
            filename=entry.filename,
            suggested_domains=tuple(domains_by_dataset.get(entry.dataset_id, ())),
            tables=tuple(tables_by_dataset.get(entry.dataset_id, ())),
            reason=entry.reason,
        )
        for entry in structured.dataset_statuses
    )
    relationships = tuple(
        ApprovedRelationshipRef(
            id=rel.id,
            left_table_name=rel.left_table_name,
            left_column_name=rel.left_column_name,
            right_table_name=rel.right_table_name,
            right_column_name=rel.right_column_name,
            cardinality=rel.cardinality,
        )
        for rel in structured.relationships
    )
    return RoutingCatalog(documents=documents, datasets=datasets, approved_relationships=relationships)
