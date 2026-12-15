"""Database-side relationship profiling. Confidence is never taken from a model."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from relay.core.config import get_settings
from relay.models.structured import GovernedRelationship, StructuredRecord
from relay.structured.query.casting import is_blank, raw_cell, trimmed_cell
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.relationships.evidence import (
    ColumnSignal,
    ProfileStats,
    RelationshipEvidence,
    build_evidence,
    family_for,
)

def discover_relationships(session: Session, workspace_id: UUID) -> list[GovernedRelationship]:
    """Profile candidate keys and upsert reviewable rows. Nothing is auto-approved."""

    settings = get_settings()
    catalog = load_workspace_catalog(session, workspace_id)
    current_versions = {
        table.version_id for table in catalog.tables
    }
    _mark_missing_versions_stale(session, workspace_id, current_versions)
    saved: list[GovernedRelationship] = []
    for left, left_col, right, right_col, family in _candidate_pairs(catalog):
        evidence, stats, oriented = _profile_pair(
            session,
            workspace_id,
            left,
            left_col,
            right,
            right_col,
            family,
            row_cap=settings.relationship_discovery_row_cap,
        )
        if oriented is None or evidence is None or stats is None:
            continue
        source_table, source_col, target_table, target_col = oriented
        row = _upsert(
            session,
            workspace_id,
            source_table,
            source_col,
            target_table,
            target_col,
            evidence,
            stats,
            auto_approve=settings.relationship_auto_approve,
        )
        saved.append(row)
    session.flush()
    return saved


def _candidate_pairs(catalog: WorkspaceCatalog):
    grouped: dict[str, list[tuple[CatalogTable, CatalogColumn]]] = {}
    for table in catalog.tables:
        for column in table.columns:
            family = family_for(source_name=column.source_name, semantic_role=column.semantic_role)
            if family is None:
                continue
            grouped.setdefault(family, []).append((table, column))
    pairs = []
    for family, entries in grouped.items():
        for index, (left, left_col) in enumerate(entries):
            for right, right_col in entries[index + 1 :]:
                if left.id == right.id:
                    continue
                pairs.append((left, left_col, right, right_col, family))
    return pairs


def _profile_stats(
    session: Session,
    workspace_id: UUID,
    left_table: UUID,
    left_ordinal: int,
    right_table: UUID,
    right_ordinal: int,
) -> ProfileStats:
    """Count keys in the database. JSON array indexes stay integers, matching the query compiler."""

    def side(table_id: UUID, ordinal: int, name: str):
        alias = StructuredRecord.__table__.alias(name)
        raw = raw_cell(alias, ordinal)
        key = trimmed_cell(raw)
        populated = (
            select(key.label("key"))
            .where(
                alias.c.workspace_id == workspace_id,
                alias.c.table_id == table_id,
                ~is_blank(raw),
            )
            .subquery()
        )
        total = session.scalar(
            select(func.count())
            .select_from(alias)
            .where(alias.c.workspace_id == workspace_id, alias.c.table_id == table_id)
        )
        non_null = session.scalar(select(func.count()).select_from(populated))
        distinct = session.scalar(select(func.count(func.distinct(populated.c.key))).select_from(populated))
        return int(total or 0), int(non_null or 0), int(distinct or 0), populated

    source_rows, source_non_null, source_distinct, source_keys = side(left_table, left_ordinal, "rel_src")
    target_rows, target_non_null, target_distinct, target_keys = side(right_table, right_ordinal, "rel_tgt")
    overlap = session.scalar(
        select(func.count()).select_from(
            select(source_keys.c.key).intersect(select(target_keys.c.key)).subquery()
        )
    )
    return ProfileStats(
        source_rows=source_rows,
        target_rows=target_rows,
        source_non_null=source_non_null,
        target_non_null=target_non_null,
        source_distinct=source_distinct,
        target_distinct=target_distinct,
        overlap_count=int(overlap or 0),
    )


def _profile_pair(
    session: Session,
    workspace_id: UUID,
    left: CatalogTable,
    left_col: CatalogColumn,
    right: CatalogTable,
    right_col: CatalogColumn,
    family: str,
    *,
    row_cap: int,
):
    if left.row_count > row_cap or right.row_count > row_cap:
        return None, None, None
    forward = _profile_stats(session, workspace_id, left.id, left_col.ordinal, right.id, right_col.ordinal)
    # Point the many side at source when only one side is unique, so joins do not fan out.
    if forward.source_unique and not forward.target_unique:
        stats = ProfileStats(
            source_rows=forward.target_rows,
            target_rows=forward.source_rows,
            source_non_null=forward.target_non_null,
            target_non_null=forward.source_non_null,
            source_distinct=forward.target_distinct,
            target_distinct=forward.source_distinct,
            overlap_count=forward.overlap_count,
        )
        source_table, source_col, target_table, target_col = right, right_col, left, left_col
    else:
        stats = forward
        source_table, source_col, target_table, target_col = left, left_col, right, right_col
    roles_match = bool(
        source_col.semantic_role
        and source_col.semantic_role == target_col.semantic_role
    )
    evidence = build_evidence(
        family=family,
        source=ColumnSignal(
            source_col.source_name,
            source_col.inferred_type,
            source_col.semantic_role,
            source_table.suggested_domain,
        ),
        target=ColumnSignal(
            target_col.source_name,
            target_col.inferred_type,
            target_col.semantic_role,
            target_table.suggested_domain,
        ),
        stats=stats,
        semantic_roles_match=roles_match,
    )
    return evidence, stats, (source_table, source_col, target_table, target_col)


def _upsert(
    session: Session,
    workspace_id: UUID,
    source: CatalogTable,
    source_col: CatalogColumn,
    target: CatalogTable,
    target_col: CatalogColumn,
    evidence: RelationshipEvidence,
    stats: ProfileStats,
    *,
    auto_approve: bool,
) -> GovernedRelationship:
    existing = session.scalar(
        select(GovernedRelationship).where(
            GovernedRelationship.workspace_id == workspace_id,
            GovernedRelationship.source_version_id == source.version_id,
            GovernedRelationship.source_column_id == source_col.id,
            GovernedRelationship.target_version_id == target.version_id,
            GovernedRelationship.target_column_id == target_col.id,
        )
    )
    payload = _evidence_payload(evidence, stats, source, source_col, target, target_col)
    validation = evidence.validation_status
    approval = "pending"
    safe = False
    if existing is not None and existing.approval_status == "rejected":
        validation = "rejected"
        approval = "rejected"
    elif existing is not None and existing.approval_status == "approved":
        approval = "approved"
        if evidence.executable_shape and evidence.validation_status != "rejected":
            validation = "approved"
            safe = True
        else:
            validation = "rejected"
            safe = False
    elif auto_approve and evidence.validation_status == "high_confidence_candidate" and evidence.executable_shape:
        validation = "approved"
        approval = "approved"
        safe = True
    if existing is None:
        row = GovernedRelationship(
            workspace_id=workspace_id,
            source_dataset_id=source.dataset_id,
            source_version_id=source.version_id,
            source_table_id=source.id,
            source_column_id=source_col.id,
            target_dataset_id=target.dataset_id,
            target_version_id=target.version_id,
            target_table_id=target.id,
            target_column_id=target_col.id,
            relationship_type=evidence.relationship_type,
            cardinality=evidence.cardinality,
            discovery_method=evidence.discovery_method,
            confidence=evidence.confidence,
            validation_status=validation,
            approval_status=approval,
            fan_out_risk=evidence.fan_out_risk,
            safe_for_execution=safe,
            explanation=evidence.explanation,
            provenance={
                "family": evidence.family,
                "method": evidence.discovery_method,
                "auto_approved": bool(safe and auto_approve),
            },
            evidence=payload,
        )
        session.add(row)
        return row
    existing.relationship_type = evidence.relationship_type
    existing.cardinality = evidence.cardinality
    existing.discovery_method = evidence.discovery_method
    existing.confidence = evidence.confidence
    existing.validation_status = validation
    existing.approval_status = approval
    existing.fan_out_risk = evidence.fan_out_risk
    existing.safe_for_execution = safe
    existing.explanation = evidence.explanation
    existing.evidence = payload
    existing.provenance = {
        **(existing.provenance or {}),
        "family": evidence.family,
        "method": evidence.discovery_method,
    }
    return existing


def _evidence_payload(evidence, stats: ProfileStats, source, source_col, target, target_col) -> dict:
    return {
        "source_rows": stats.source_rows,
        "target_rows": stats.target_rows,
        "source_non_null": stats.source_non_null,
        "target_non_null": stats.target_non_null,
        "source_distinct": stats.source_distinct,
        "target_distinct": stats.target_distinct,
        "source_unique": stats.source_unique,
        "target_unique": stats.target_unique,
        "overlap_count": stats.overlap_count,
        "referential_coverage": str(evidence.referential_coverage),
        "source_null_percentage": str(evidence.source_null_percentage),
        "target_null_percentage": str(evidence.target_null_percentage),
        "type_compatible": evidence.types_compatible,
        "source_type": source_col.inferred_type,
        "target_type": target_col.inferred_type,
        "source_column": source_col.source_name,
        "target_column": target_col.source_name,
        "source_dataset": source.dataset_name,
        "target_dataset": target.dataset_name,
        "warnings": list(evidence.warnings),
        "confidence": str(evidence.confidence),
    }


def _mark_missing_versions_stale(session: Session, workspace_id: UUID, current_versions: set[UUID]) -> None:
    rows = session.scalars(
        select(GovernedRelationship).where(GovernedRelationship.workspace_id == workspace_id)
    ).all()
    for row in rows:
        if row.source_version_id in current_versions and row.target_version_id in current_versions:
            continue
        row.validation_status = "stale"
        row.safe_for_execution = False
        row.explanation = (
            (row.explanation or "")
            + " This relationship was validated against a dataset version that is no longer current."
        ).strip()
