"""Workspace-scoped structured datasets.

Records keep the original cell text in JSONB. Column metadata records the
inferred type and any semantic role separately, so an unfamiliar file can be
stored without a domain table and queried safely later. These tables do not
reference documents, chunks, or the legacy import mapper.
"""

import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from relay.models.base import Base
from relay.models.enums import (
    ColumnValidationStatus,
    CurrencyProvenance,
    InferredDataType,
    IssueSeverity,
    SemanticOrigin,
    StructuredDatasetStatus,
    StructuredFileType,
)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _in(column: str, enum_cls: type[Enum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum_cls)
    return f"{column} IN ({values})"


class StructuredDataset(Base):
    __tablename__ = "structured_datasets"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="name_present"),
        UniqueConstraint("id", "workspace_id", name="uq_structured_datasets_id_workspace"),
        ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_structured_datasets_workspace",
            ondelete="RESTRICT",
        ),
        Index("ix_structured_datasets_workspace_id", "workspace_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class StructuredDatasetVersion(Base):
    __tablename__ = "structured_dataset_versions"
    __table_args__ = (
        CheckConstraint(_in("status", StructuredDatasetStatus), name="status"),
        CheckConstraint(_in("file_type", StructuredFileType), name="file_type"),
        CheckConstraint("file_size >= 0", name="file_size_nonnegative"),
        CheckConstraint("checksum ~ '^[0-9a-f]{64}$'", name="checksum_sha256"),
        CheckConstraint("length(btrim(filename)) > 0", name="filename_present"),
        CheckConstraint("length(btrim(content_type)) > 0", name="content_type_present"),
        CheckConstraint("length(btrim(storage_key)) > 0", name="storage_key_present"),
        CheckConstraint("version_number >= 1", name="version_number_positive"),
        CheckConstraint(
            "sheet_count >= 0 AND row_count >= 0 AND column_count >= 0",
            name="counts_nonnegative",
        ),
        CheckConstraint("error_count >= 0 AND warning_count >= 0", name="issue_counts_nonnegative"),
        UniqueConstraint("id", "workspace_id", name="uq_structured_dataset_versions_id_workspace"),
        UniqueConstraint(
            "dataset_id",
            "version_number",
            name="uq_structured_dataset_versions_dataset_number",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "workspace_id"],
            ["structured_datasets.id", "structured_datasets.workspace_id"],
            name="fk_structured_dataset_versions_dataset",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["previous_version_id"],
            ["structured_dataset_versions.id"],
            name="fk_structured_dataset_versions_previous",
            ondelete="SET NULL",
        ),
        Index(
            "uq_structured_dataset_versions_current",
            "dataset_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index("ix_structured_dataset_versions_workspace_id", "workspace_id"),
        Index("ix_structured_dataset_versions_previous_version_id", "previous_version_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer)
    previous_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    filename: Mapped[str] = mapped_column(String(255))
    file_type: Mapped[str] = mapped_column(String(8))
    content_type: Mapped[str] = mapped_column(String(128))
    file_size: Mapped[int] = mapped_column(BigInteger)
    checksum: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(32))
    error_detail: Mapped[str | None] = mapped_column(Text)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False)
    sheet_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    row_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    column_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    warning_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    uploaded_at: Mapped[datetime] = _created_at()


class StructuredTable(Base):
    __tablename__ = "structured_tables"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="name_present"),
        CheckConstraint("position >= 0", name="position_nonnegative"),
        CheckConstraint(
            "row_count >= 0 AND column_count >= 0 AND blank_row_count >= 0",
            name="counts_nonnegative",
        ),
        CheckConstraint(
            "domain_confidence IS NULL OR (domain_confidence >= 0 AND domain_confidence <= 1)",
            name="domain_confidence_range",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_structured_tables_id_workspace"),
        UniqueConstraint("id", "version_id", name="uq_structured_tables_id_version"),
        UniqueConstraint("version_id", "position", name="uq_structured_tables_version_position"),
        UniqueConstraint("version_id", "name", name="uq_structured_tables_version_name"),
        ForeignKeyConstraint(
            ["version_id", "workspace_id"],
            ["structured_dataset_versions.id", "structured_dataset_versions.workspace_id"],
            name="fk_structured_tables_version",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(255))
    row_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    column_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    blank_row_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    is_empty: Mapped[bool] = mapped_column(Boolean, nullable=False)
    suggested_domain: Mapped[str | None] = mapped_column(String(64))
    domain_confidence: Mapped[float | None] = mapped_column(Numeric(4, 3))


class StructuredColumn(Base):
    __tablename__ = "structured_columns"
    __table_args__ = (
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("length(btrim(source_name)) > 0", name="source_name_present"),
        CheckConstraint(_in("inferred_type", InferredDataType), name="inferred_type"),
        CheckConstraint(_in("semantic_origin", SemanticOrigin), name="semantic_origin"),
        CheckConstraint(_in("validation_status", ColumnValidationStatus), name="validation_status"),
        CheckConstraint(
            "null_count >= 0 AND distinct_count >= 0 AND duplicate_count >= 0",
            name="counts_nonnegative",
        ),
        CheckConstraint(
            "semantic_confidence IS NULL OR (semantic_confidence >= 0 AND semantic_confidence <= 1)",
            name="semantic_confidence_range",
        ),
        CheckConstraint(
            "(semantic_origin = 'unresolved' AND validation_status = 'unresolved' AND semantic_role IS NULL) "
            "OR (semantic_origin = 'system' AND validation_status = 'inferred' AND semantic_role IS NOT NULL) "
            "OR (semantic_origin = 'user' AND validation_status = 'confirmed' AND semantic_role IS NOT NULL)",
            name="semantic_assignment",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_structured_columns_id_workspace"),
        UniqueConstraint("id", "table_id", name="uq_structured_columns_id_table"),
        UniqueConstraint("table_id", "ordinal", name="uq_structured_columns_table_ordinal"),
        ForeignKeyConstraint(
            ["table_id", "workspace_id"],
            ["structured_tables.id", "structured_tables.workspace_id"],
            name="fk_structured_columns_table",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    table_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer)
    source_name: Mapped[str] = mapped_column(Text)
    inferred_type: Mapped[str] = mapped_column(String(32))
    semantic_role: Mapped[str | None] = mapped_column(String(64))
    semantic_confidence: Mapped[float | None] = mapped_column(Numeric(4, 3))
    semantic_origin: Mapped[str] = mapped_column(String(32))
    validation_status: Mapped[str] = mapped_column(String(32))
    null_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    distinct_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    duplicate_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    sample_values: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        server_default=func.jsonb_build_array(),
    )
    min_value: Mapped[str | None] = mapped_column(Text)
    max_value: Mapped[str | None] = mapped_column(Text)
    candidates: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        server_default=func.jsonb_build_array(),
    )


class StructuredRecord(Base):
    __tablename__ = "structured_records"
    __table_args__ = (
        CheckConstraint("row_index >= 0", name="row_index_nonnegative"),
        UniqueConstraint("table_id", "row_index", name="uq_structured_records_table_row"),
        ForeignKeyConstraint(
            ["table_id", "workspace_id"],
            ["structured_tables.id", "structured_tables.workspace_id"],
            name="fk_structured_records_table",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    table_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    row_index: Mapped[int] = mapped_column(Integer)
    source_values: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        server_default=func.jsonb_build_array(),
    )


class StructuredIssue(Base):
    __tablename__ = "structured_issues"
    __table_args__ = (
        CheckConstraint(_in("severity", IssueSeverity), name="severity"),
        CheckConstraint("length(btrim(code)) > 0", name="code_present"),
        CheckConstraint("length(btrim(message)) > 0", name="message_present"),
        CheckConstraint("row_index IS NULL OR row_index >= 0", name="row_index_nonnegative"),
        CheckConstraint("column_id IS NULL OR table_id IS NOT NULL", name="column_requires_table"),
        UniqueConstraint("id", "workspace_id", name="uq_structured_issues_id_workspace"),
        ForeignKeyConstraint(
            ["version_id", "workspace_id"],
            ["structured_dataset_versions.id", "structured_dataset_versions.workspace_id"],
            name="fk_structured_issues_version",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["table_id", "version_id"],
            ["structured_tables.id", "structured_tables.version_id"],
            name="fk_structured_issues_table",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["column_id", "table_id"],
            ["structured_columns.id", "structured_columns.table_id"],
            name="fk_structured_issues_column",
            ondelete="CASCADE",
        ),
        Index("ix_structured_issues_version_id", "version_id"),
        Index("ix_structured_issues_table_id", "table_id"),
        Index("ix_structured_issues_column_id", "column_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    table_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    column_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    row_index: Mapped[int | None] = mapped_column(Integer)
    severity: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    source_value: Mapped[str | None] = mapped_column(Text)


class WorkspaceHeadcountConfig(Base):
    """One authoritative headcount dataset per workspace.

    The dataset reference is set to NULL when the dataset is deleted, while
    the row and its name snapshot stay so the assistant can report that the
    configured source is unavailable instead of silently picking another.
    """

    __tablename__ = "workspace_headcount_configs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"],
            name="fk_workspace_headcount_configs_workspace", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["headcount_dataset_id", "workspace_id"],
            ["structured_datasets.id", "structured_datasets.workspace_id"],
            name="fk_workspace_headcount_configs_dataset", ondelete="SET NULL (headcount_dataset_id)",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    headcount_dataset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dataset_name_snapshot: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class StructuredColumnCorrection(Base):
    """Audit row for one semantic-role correction. Insert-only in practice."""

    __tablename__ = "structured_column_corrections"
    __table_args__ = (
        CheckConstraint("length(btrim(source_name)) > 0", name="source_name_present"),
        CheckConstraint("length(btrim(reason)) > 0", name="reason_present"),
        ForeignKeyConstraint(
            ["dataset_id", "workspace_id"],
            ["structured_datasets.id", "structured_datasets.workspace_id"],
            name="fk_column_corrections_dataset", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["version_id", "workspace_id"],
            ["structured_dataset_versions.id", "structured_dataset_versions.workspace_id"],
            name="fk_column_corrections_version", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["column_id", "table_id"],
            ["structured_columns.id", "structured_columns.table_id"],
            name="fk_column_corrections_column", ondelete="CASCADE",
        ),
        Index("ix_column_corrections_column_id", "column_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    table_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    column_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_name: Mapped[str] = mapped_column(Text)
    original_role: Mapped[str | None] = mapped_column(String(64))
    corrected_role: Mapped[str | None] = mapped_column(String(64))
    original_origin: Mapped[str | None] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    provenance: Mapped[str] = mapped_column(String(64), server_default=text("'user_correction'"))
    created_at: Mapped[datetime] = _created_at()


class DatasetCurrencyMetadata(Base):
    """Explicit dataset-version currency. Never inferred from documents."""

    __tablename__ = "dataset_currency_metadata"
    __table_args__ = (
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_code_iso"),
        CheckConstraint(_in("provenance_type", CurrencyProvenance), name="provenance_type"),
        CheckConstraint("length(btrim(source_reference)) > 0", name="source_reference_present"),
        UniqueConstraint("version_id", name="uq_dataset_currency_metadata_version"),
        ForeignKeyConstraint(
            ["dataset_id", "workspace_id"],
            ["structured_datasets.id", "structured_datasets.workspace_id"],
            name="fk_currency_metadata_dataset", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["version_id", "workspace_id"],
            ["structured_dataset_versions.id", "structured_dataset_versions.workspace_id"],
            name="fk_currency_metadata_version", ondelete="CASCADE",
        ),
        Index("ix_currency_metadata_dataset_id", "dataset_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3))
    provenance_type: Mapped[str] = mapped_column(String(32))
    source_reference: Mapped[str] = mapped_column(Text)
    supplied_by: Mapped[str] = mapped_column(String(128), server_default=text("'workspace_admin'"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class GovernedRelationship(Base):
    """Workspace-scoped relationship validated against exact dataset versions.

    Approval is separate from discovery. A new dataset version does not keep
    an older approval executable.
    """

    __tablename__ = "governed_relationships"
    __table_args__ = (
        CheckConstraint(
            "relationship_type IN ('primary_to_foreign', 'business_key', 'composite_key', 'derived')",
            name="relationship_type",
        ),
        CheckConstraint(
            "cardinality IN ('one_to_one', 'one_to_many', 'many_to_one', 'many_to_many')",
            name="cardinality",
        ),
        CheckConstraint(
            "discovery_method IN ('semantic_role', 'column_alias', 'value_overlap', 'manual')",
            name="discovery_method",
        ),
        CheckConstraint(
            "validation_status IN ('high_confidence_candidate', 'needs_review', 'rejected', 'approved', 'stale')",
            name="validation_status",
        ),
        CheckConstraint(
            "approval_status IN ('pending', 'approved', 'rejected')",
            name="approval_status",
        ),
        CheckConstraint(
            "fan_out_risk IN ('none', 'controlled', 'unsafe')",
            name="fan_out_risk",
        ),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint(
            "safe_for_execution = false OR ("
            "approval_status = 'approved' AND validation_status = 'approved' "
            "AND cardinality IN ('one_to_one', 'many_to_one') AND fan_out_risk <> 'unsafe')",
            name="execution_requires_approval",
        ),
        UniqueConstraint(
            "workspace_id",
            "source_version_id",
            "source_column_id",
            "target_version_id",
            "target_column_id",
            name="uq_governed_relationships_version_columns",
        ),
        ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_governed_relationships_workspace",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["source_dataset_id", "workspace_id"],
            ["structured_datasets.id", "structured_datasets.workspace_id"],
            name="fk_governed_relationships_source_dataset",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["target_dataset_id", "workspace_id"],
            ["structured_datasets.id", "structured_datasets.workspace_id"],
            name="fk_governed_relationships_target_dataset",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["source_version_id", "workspace_id"],
            ["structured_dataset_versions.id", "structured_dataset_versions.workspace_id"],
            name="fk_governed_relationships_source_version",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["target_version_id", "workspace_id"],
            ["structured_dataset_versions.id", "structured_dataset_versions.workspace_id"],
            name="fk_governed_relationships_target_version",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["source_table_id", "source_version_id"],
            ["structured_tables.id", "structured_tables.version_id"],
            name="fk_governed_relationships_source_table",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["target_table_id", "target_version_id"],
            ["structured_tables.id", "structured_tables.version_id"],
            name="fk_governed_relationships_target_table",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["source_column_id", "source_table_id"],
            ["structured_columns.id", "structured_columns.table_id"],
            name="fk_governed_relationships_source_column",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["target_column_id", "target_table_id"],
            ["structured_columns.id", "structured_columns.table_id"],
            name="fk_governed_relationships_target_column",
            ondelete="CASCADE",
        ),
        Index("ix_governed_relationships_workspace_id", "workspace_id"),
        Index(
            "ix_governed_relationships_workspace_status",
            "workspace_id",
            "approval_status",
            "validation_status",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_table_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_column_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_table_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_column_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    relationship_type: Mapped[str] = mapped_column(String(32))
    cardinality: Mapped[str] = mapped_column(String(32))
    discovery_method: Mapped[str] = mapped_column(String(32))
    confidence: Mapped[float] = mapped_column(Numeric(5, 4))
    validation_status: Mapped[str] = mapped_column(String(32))
    approval_status: Mapped[str] = mapped_column(String(32), server_default=text("'pending'"))
    fan_out_risk: Mapped[str] = mapped_column(String(16))
    safe_for_execution: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    explanation: Mapped[str | None] = mapped_column(Text)
    provenance: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
