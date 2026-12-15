"""Workspace-scoped relationship discovery and approval."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from relay.api.deps import get_session
from relay.api.errors import APIError
from relay.api.workspace_context import WorkspaceContext, require_workspace
from relay.models.structured import GovernedRelationship
from relay.schemas.governed_relationships import (
    GraphEdgeView,
    GraphNodeView,
    RelationshipGraphView,
    RelationshipListView,
    RelationshipView,
)
from relay.structured.errors import StructuredError
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.relationships.discover import discover_relationships
from relay.structured.relationships.store import (
    approve_relationship,
    block_reason,
    get_relationship,
    list_relationships,
    reject_relationship,
    revalidate_relationships,
)

router = APIRouter(tags=["relationships"])


def _actor(context: WorkspaceContext) -> str:
    if context.principal_id is not None:
        return str(context.principal_id)
    return "workspace_operator"


def _decision(row: GovernedRelationship) -> tuple[str | None, datetime | None]:
    provenance = row.provenance if isinstance(row.provenance, dict) else {}
    decisions = provenance.get("decisions")
    if not isinstance(decisions, list) or not decisions:
        return None, None
    latest = decisions[-1]
    if not isinstance(latest, dict):
        return None, None
    actor = latest.get("actor")
    raw_at = latest.get("at")
    parsed = None
    if isinstance(raw_at, str):
        try:
            parsed = datetime.fromisoformat(raw_at)
        except ValueError:
            parsed = None
    return (str(actor) if actor else None), parsed


def _view(row: GovernedRelationship) -> RelationshipView:
    actor, decided_at = _decision(row)
    return RelationshipView(
        id=row.id,
        source_dataset_id=row.source_dataset_id,
        source_version_id=row.source_version_id,
        source_table_id=row.source_table_id,
        source_column_id=row.source_column_id,
        target_dataset_id=row.target_dataset_id,
        target_version_id=row.target_version_id,
        target_table_id=row.target_table_id,
        target_column_id=row.target_column_id,
        relationship_type=row.relationship_type,
        cardinality=row.cardinality,
        discovery_method=row.discovery_method,
        confidence=str(row.confidence),
        validation_status=row.validation_status,
        approval_status=row.approval_status,
        fan_out_risk=row.fan_out_risk,
        safe_for_execution=row.safe_for_execution,
        explanation=row.explanation,
        evidence=row.evidence or {},
        block_reason=block_reason(row),
        decision_actor=actor,
        decision_at=decided_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _api_error(exc: StructuredError) -> APIError:
    status = exc.status_code or 400
    return APIError(status, exc.code, exc.message)


@router.get("/relationships", response_model=RelationshipListView)
def get_relationships(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipListView:
    return RelationshipListView(relationships=[_view(row) for row in list_relationships(session, context.workspace_id)])


@router.post("/relationships/discover", response_model=RelationshipListView)
def post_discover(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipListView:
    rows = discover_relationships(session, context.workspace_id)
    return RelationshipListView(relationships=[_view(row) for row in rows])


@router.post("/relationships/revalidate", response_model=RelationshipListView)
def post_revalidate(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipListView:
    rows = revalidate_relationships(session, context.workspace_id)
    return RelationshipListView(relationships=[_view(row) for row in rows])


@router.get("/relationships/graph", response_model=RelationshipGraphView)
def get_graph(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipGraphView:
    catalog = load_workspace_catalog(session, context.workspace_id)
    nodes = [
        GraphNodeView(
            table_id=table.id,
            dataset_id=table.dataset_id,
            dataset_name=table.dataset_name,
            table_name=table.name,
            version_id=table.version_id,
            version_number=table.version_number,
        )
        for table in catalog.tables
    ]
    edges = [
        GraphEdgeView(
            id=rel.id,
            source_table_id=rel.left_table_id,
            target_table_id=rel.right_table_id,
            source_column=rel.left_column_name,
            target_column=rel.right_column_name,
            cardinality=rel.cardinality,
            validation_status="approved",
            approval_status="approved",
        )
        for rel in catalog.relationships
    ]
    return RelationshipGraphView(nodes=nodes, edges=edges)


@router.get("/relationships/{relationship_id}", response_model=RelationshipView)
def get_one(
    relationship_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipView:
    try:
        return _view(get_relationship(session, context.workspace_id, relationship_id))
    except StructuredError as exc:
        raise _api_error(exc) from exc


@router.post("/relationships/{relationship_id}/approve", response_model=RelationshipView)
def post_approve(
    relationship_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipView:
    try:
        return _view(approve_relationship(session, context.workspace_id, relationship_id, actor=_actor(context)))
    except StructuredError as exc:
        raise _api_error(exc) from exc


@router.post("/relationships/{relationship_id}/reject", response_model=RelationshipView)
def post_reject(
    relationship_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> RelationshipView:
    try:
        return _view(reject_relationship(session, context.workspace_id, relationship_id, actor=_actor(context)))
    except StructuredError as exc:
        raise _api_error(exc) from exc
