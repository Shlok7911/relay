"""Approve, reject, and revalidate governed relationships inside one workspace."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from relay.core.config import get_settings
from relay.models.structured import GovernedRelationship
from relay.structured.errors import StructuredError
from relay.structured.query.catalog import CatalogRelationship, CatalogTable, WorkspaceCatalog
from relay.structured.relationships.discover import discover_relationships

_EXECUTABLE_CARDINALITY = frozenset({"one_to_one", "many_to_one"})


def list_relationships(session: Session, workspace_id: UUID) -> list[GovernedRelationship]:
    return list(
        session.scalars(
            select(GovernedRelationship)
            .where(GovernedRelationship.workspace_id == workspace_id)
            .order_by(GovernedRelationship.created_at.asc(), GovernedRelationship.id.asc())
        ).all()
    )


def get_relationship(session: Session, workspace_id: UUID, relationship_id: UUID) -> GovernedRelationship:
    row = session.scalar(
        select(GovernedRelationship).where(
            GovernedRelationship.id == relationship_id,
            GovernedRelationship.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise StructuredError("relationship_not_found", "That relationship does not exist in this workspace.", status_code=404)
    return row


def approve_relationship(
    session: Session,
    workspace_id: UUID,
    relationship_id: UUID,
    *,
    actor: str | None = None,
) -> GovernedRelationship:
    row = get_relationship(session, workspace_id, relationship_id)
    _require_approvable(row)
    row.approval_status = "approved"
    row.validation_status = "approved"
    row.safe_for_execution = True
    _record_decision(row, "approved", actor)
    session.flush()
    return row


def reject_relationship(
    session: Session,
    workspace_id: UUID,
    relationship_id: UUID,
    *,
    actor: str | None = None,
) -> GovernedRelationship:
    row = get_relationship(session, workspace_id, relationship_id)
    if row.validation_status == "stale":
        raise StructuredError(
            "relationship_stale",
            "This relationship was validated against a dataset version that is no longer current.",
            status_code=409,
        )
    row.approval_status = "rejected"
    row.validation_status = "rejected"
    row.safe_for_execution = False
    _record_decision(row, "rejected", actor)
    session.flush()
    return row


def revalidate_relationships(session: Session, workspace_id: UUID) -> list[GovernedRelationship]:
    """Re-profile current versions. Previous approvals survive only when the new evidence is still safe."""

    return discover_relationships(session, workspace_id)


def mark_version_relationships_stale(session: Session, workspace_id: UUID, version_id: UUID) -> int:
    rows = session.scalars(
        select(GovernedRelationship).where(
            GovernedRelationship.workspace_id == workspace_id,
            (
                (GovernedRelationship.source_version_id == version_id)
                | (GovernedRelationship.target_version_id == version_id)
            ),
        )
    ).all()
    for row in rows:
        row.validation_status = "stale"
        row.safe_for_execution = False
        note = " Dataset version changed, so this relationship must be rediscovered and approved again."
        if note.strip() not in (row.explanation or ""):
            row.explanation = ((row.explanation or "") + note).strip()
    session.flush()
    return len(rows)


def approved_catalog_relationships(
    session: Session,
    workspace_id: UUID,
    tables: tuple[CatalogTable, ...],
) -> tuple[CatalogRelationship, ...]:
    """Only current, approved, non-stale relationships become executable joins."""

    by_table = {table.id: table for table in tables}
    rows = session.scalars(
        select(GovernedRelationship).where(
            GovernedRelationship.workspace_id == workspace_id,
            GovernedRelationship.safe_for_execution.is_(True),
            GovernedRelationship.approval_status == "approved",
            GovernedRelationship.validation_status == "approved",
        )
    ).all()
    found: list[CatalogRelationship] = []
    for row in rows:
        source = by_table.get(row.source_table_id)
        target = by_table.get(row.target_table_id)
        if source is None or target is None:
            continue
        if source.version_id != row.source_version_id or target.version_id != row.target_version_id:
            continue
        if source.dataset_id != row.source_dataset_id or target.dataset_id != row.target_dataset_id:
            continue
        if row.cardinality not in _EXECUTABLE_CARDINALITY or row.fan_out_risk == "unsafe":
            continue
        source_col = source.column_by_id(row.source_column_id)
        target_col = target.column_by_id(row.target_column_id)
        if source_col is None or target_col is None:
            continue
        coverage = _coverage(row.evidence)
        found.append(
            CatalogRelationship(
                id=str(row.id),
                left_dataset_id=source.dataset_id,
                left_table_id=source.id,
                left_table_name=source.name,
                left_column_id=source_col.id,
                left_column_name=source_col.source_name,
                right_dataset_id=target.dataset_id,
                right_table_id=target.id,
                right_table_name=target.name,
                right_column_id=target_col.id,
                right_column_name=target_col.source_name,
                semantic_role=row.provenance.get("family", source_col.semantic_role or "business_key")
                if isinstance(row.provenance, dict)
                else (source_col.semantic_role or "business_key"),
                cardinality=row.cardinality,  # type: ignore[arg-type]
                right_is_unique=row.cardinality in {"many_to_one", "one_to_one"},
                safe_for_aggregation=True,
                explanation=row.explanation or "",
                referential_coverage=coverage,
            )
        )
    return tuple(found)


def graph_from_catalog(catalog: WorkspaceCatalog):
    from relay.structured.relationships.graph import GraphEdge

    return tuple(
        GraphEdge(
            id=rel.id,
            left_table_id=rel.left_table_id,
            right_table_id=rel.right_table_id,
            cardinality=rel.cardinality,
            left_column_name=rel.left_column_name,
            right_column_name=rel.right_column_name,
        )
        for rel in catalog.relationships
    )


def block_reason(row: GovernedRelationship) -> str | None:
    """Why a catalog row cannot be used in a query. None means it is executable."""

    if row.safe_for_execution:
        return None
    if row.validation_status == "stale":
        return "Dataset versions changed. Revalidate and approve this relationship before a query can use it."
    if row.fan_out_risk == "unsafe" or row.cardinality in {"many_to_many", "one_to_many"}:
        return "This relationship can multiply rows, so queries cannot use it."
    if row.validation_status == "rejected" or row.approval_status == "rejected":
        return "This relationship was rejected and is not used in queries."
    if row.approval_status == "pending":
        return "Approval is required. A discovered relationship is not executable."
    return "This relationship is not executable."


def _record_decision(row: GovernedRelationship, action: str, actor: str | None) -> None:
    provenance = dict(row.provenance or {})
    decisions = list(provenance.get("decisions") or [])
    decisions.append(
        {
            "action": action,
            "actor": actor or "workspace_operator",
            "at": datetime.now(timezone.utc).isoformat(),
        }
    )
    provenance["decisions"] = decisions[-20:]
    row.provenance = provenance
    flag_modified(row, "provenance")


def _require_approvable(row: GovernedRelationship) -> None:
    if row.validation_status == "stale":
        raise StructuredError(
            "relationship_stale",
            "This relationship was validated against a dataset version that is no longer current.",
            status_code=409,
        )
    if row.validation_status == "rejected" and row.approval_status != "pending":
        raise StructuredError(
            "relationship_rejected",
            "This relationship was rejected because the profiled keys are not safe to join.",
            status_code=409,
        )
    if row.fan_out_risk == "unsafe" or row.cardinality not in _EXECUTABLE_CARDINALITY:
        raise StructuredError(
            "relationship_unsafe",
            "This relationship can fan out or is many-to-many, so it cannot be approved for execution.",
            status_code=409,
        )
    evidence = row.evidence or {}
    if evidence.get("type_compatible") is False:
        raise StructuredError(
            "relationship_incompatible",
            "The join columns do not have compatible types.",
            status_code=409,
        )
    overlap = int(evidence.get("overlap_count") or 0)
    if overlap <= 0:
        raise StructuredError(
            "relationship_no_overlap",
            "The columns have no shared values, so the relationship cannot be approved.",
            status_code=409,
        )
    coverage = _coverage(evidence)
    minimum = Decimal(str(get_settings().relationship_min_approval_coverage))
    if coverage is None or Decimal(str(coverage)) < minimum:
        raise StructuredError(
            "relationship_low_coverage",
            "Referential coverage is too low to approve this relationship for execution.",
            status_code=409,
        )


def _coverage(evidence: dict | None) -> float | None:
    if not evidence:
        return None
    raw = evidence.get("referential_coverage")
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None
