"""Ingestion metadata tables.

These rows describe uploads, profiles, previews, and provenance. Operational
company records live in ``operational.py``. Candidates are overlap hints, not
foreign keys. ``canonical_row_id`` stays without a foreign key because one
column cannot reference every operational table.
"""

import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    literal_column,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from relay.models.base import Base
from relay.models.enums import (
    AssistRunStatus,
    CandidateKind,
    FieldDisposition,
    ImportJobStatus,
    IssueOrigin,
    IssueSeverity,
    LinkStatus,
    MappingOrigin,
    MappingProfileStatus,
    PreviewAction,
    ProvenanceAction,
    RelationshipCardinality,
    RelationshipConfirmation,
    RelationshipDangling,
    RelationshipDefinitionOrigin,
    RelationshipDefinitionRole,
    RelationshipDefinitionStatus,
    ResolutionScope,
    RowOutcome,
    value_enum,
)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _in(column: str, enum_cls: type[Enum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum_cls)
    return f"{column} IN ({values})"


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="name_present"),
        CheckConstraint("length(btrim(slug)) > 0", name="slug_present"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    created_at: Mapped[datetime] = _created_at()

    jobs: Mapped[list["ImportJob"]] = relationship(back_populates="workspace")
    mapping_profiles: Mapped[list["MappingProfile"]] = relationship(back_populates="workspace")


class SchemaVersion(Base):
    """Insert-only copy of the code registry. A trigger rejects updates."""

    __tablename__ = "schema_versions"
    __table_args__ = (CheckConstraint("length(btrim(version)) > 0", name="version_present"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    version: Mapped[str] = mapped_column(String(32), unique=True)
    document: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()

    mapping_profiles: Mapped[list["MappingProfile"]] = relationship(back_populates="schema_version")


class MappingProfile(Base):
    __tablename__ = "mapping_profiles"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "name",
            "version",
            name="uq_mapping_profiles_workspace_name_version",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(_in("status", MappingProfileStatus), name="status"),
        CheckConstraint("length(btrim(name)) > 0", name="name_present"),
        CheckConstraint(
            "structural_fingerprint ~ '^[0-9a-fA-F]{64}$'",
            name="fingerprint_sha256",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_mapping_profiles_id_workspace"),
        UniqueConstraint(
            "id",
            "workspace_id",
            "schema_version_id",
            name="uq_mapping_profiles_id_workspace_schema",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[MappingProfileStatus] = mapped_column(
        value_enum(MappingProfileStatus, "mapping_profile_status")
    )
    schema_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("schema_versions.id", ondelete="RESTRICT"),
        index=True,
    )
    structural_fingerprint: Mapped[str] = mapped_column(String(64))
    structure: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()

    workspace: Mapped[Workspace] = relationship(back_populates="mapping_profiles")
    schema_version: Mapped[SchemaVersion] = relationship(back_populates="mapping_profiles")
    field_mappings: Mapped[list["FieldMapping"]] = relationship(
        back_populates="profile",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    jobs: Mapped[list["ImportJob"]] = relationship(
        back_populates="mapping_profile",
        primaryjoin="MappingProfile.id == foreign(ImportJob.mapping_profile_id)",
    )


class FieldMapping(Base):
    __tablename__ = "field_mappings"
    __table_args__ = (
        UniqueConstraint(
            "profile_id",
            "sheet_name",
            "source_field",
            name="uq_field_mappings_profile_sheet_source",
        ),
        CheckConstraint("length(btrim(source_field)) > 0", name="source_field_present"),
        CheckConstraint("rank_score >= 0 AND rank_score <= 1", name="rank_score_range"),
        CheckConstraint(_in("disposition", FieldDisposition), name="disposition"),
        CheckConstraint(_in("origin", MappingOrigin), name="origin"),
        CheckConstraint(
            "(disposition = 'map' AND canonical_entity IS NOT NULL AND canonical_field IS NOT NULL) "
            "OR (disposition IN ('custom', 'ignore') AND canonical_field IS NULL)",
            name="disposition_field",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mapping_profiles.id", ondelete="CASCADE"),
        index=True,
    )
    sheet_name: Mapped[str] = mapped_column(String(255))
    source_field: Mapped[str] = mapped_column(String(255))
    canonical_entity: Mapped[str | None] = mapped_column(String(64))
    canonical_field: Mapped[str | None] = mapped_column(String(64))
    disposition: Mapped[FieldDisposition] = mapped_column(
        value_enum(FieldDisposition, "field_disposition")
    )
    transform_spec: Mapped[str | None] = mapped_column(String(255))
    rank_score: Mapped[float] = mapped_column(Float)
    explanation: Mapped[list] = mapped_column(JSONB)
    origin: Mapped[MappingOrigin] = mapped_column(value_enum(MappingOrigin, "mapping_origin"))

    profile: Mapped[MappingProfile] = relationship(back_populates="field_mappings")


class ImportJob(Base):
    __tablename__ = "import_jobs"
    __table_args__ = (
        CheckConstraint("mapping_revision >= 0", name="mapping_revision_nonnegative"),
        CheckConstraint(_in("status", ImportJobStatus), name="status"),
        CheckConstraint("sha256 ~ '^[0-9a-fA-F]{64}$'", name="sha256_hex"),
        CheckConstraint("length(btrim(filename)) > 0", name="filename_present"),
        Index(
            "uq_import_jobs_one_committing_per_workspace",
            "workspace_id",
            unique=True,
            postgresql_where=text("status = 'committing'"),
        ),
        ForeignKeyConstraint(
            ["mapping_profile_id", "workspace_id"],
            ["mapping_profiles.id", "mapping_profiles.workspace_id"],
            name="fk_import_jobs_profile_workspace_mapping_profiles",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_import_jobs_id_workspace"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        index=True,
    )
    status: Mapped[ImportJobStatus] = mapped_column(value_enum(ImportJobStatus, "import_job_status"))
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    mapping_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mapping_profiles.id", ondelete="SET NULL"),
        index=True,
    )
    mapping_revision: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    allow_partial: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    workspace: Mapped[Workspace] = relationship(back_populates="jobs")
    mapping_profile: Mapped[MappingProfile | None] = relationship(
        back_populates="jobs",
        primaryjoin="foreign(ImportJob.mapping_profile_id) == MappingProfile.id",
    )
    dataset: Mapped["UploadedDataset | None"] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    previews: Mapped[list["ImportPreview"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="ImportPreview.job_id",
        primaryjoin="ImportPreview.job_id == ImportJob.id",
    )
    issues: Mapped[list["ImportIssue"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="ImportIssue.job_id",
        primaryjoin="ImportIssue.job_id == ImportJob.id",
    )
    provenance: Mapped[list["ImportProvenance"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="ImportProvenance.job_id",
        primaryjoin="ImportProvenance.job_id == ImportJob.id",
    )
    resolutions: Mapped[list["RelationshipResolution"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    relationship_detections: Mapped[list["ImportRelationshipDetection"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    relationship_definitions: Mapped[list["ImportRelationshipDefinition"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="ImportRelationshipDefinition.job_id",
        overlaps="definitions,detection",
    )


class UploadedDataset(Base):
    __tablename__ = "uploaded_datasets"
    __table_args__ = (
        CheckConstraint("size >= 0", name="size_nonnegative"),
        CheckConstraint("checksum ~ '^[0-9a-fA-F]{64}$'", name="checksum_sha256"),
        CheckConstraint("length(btrim(storage_key)) > 0", name="storage_key_present"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("import_jobs.id", ondelete="CASCADE"),
        unique=True,
    )
    storage_key: Mapped[str] = mapped_column(String(500))
    media_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(BigInteger)
    checksum: Mapped[str] = mapped_column(String(64))

    job: Mapped[ImportJob] = relationship(back_populates="dataset")
    sheets: Mapped[list["DatasetSheet"]] = relationship(
        back_populates="dataset",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DatasetSheet(Base):
    __tablename__ = "dataset_sheets"
    __table_args__ = (
        UniqueConstraint("dataset_id", "name", name="uq_dataset_sheets_dataset_name"),
        CheckConstraint("row_count >= 0 AND column_count >= 0", name="dimensions_nonnegative"),
        CheckConstraint("header_row >= 0", name="header_row_nonnegative"),
        CheckConstraint("classification_rank >= 0", name="classification_rank_nonnegative"),
        UniqueConstraint("id", "dataset_id", name="uq_dataset_sheets_id_dataset"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("uploaded_datasets.id", ondelete="CASCADE"),
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255))
    row_count: Mapped[int] = mapped_column(Integer)
    column_count: Mapped[int] = mapped_column(Integer)
    header_row: Mapped[int] = mapped_column(
        Integer,
        comment="Zero-based index of the header row in the source file.",
    )
    classified_entity: Mapped[str | None] = mapped_column(String(64))
    classification_rank: Mapped[float] = mapped_column(Float)

    dataset: Mapped[UploadedDataset] = relationship(back_populates="sheets")
    column_profiles: Mapped[list["ColumnProfile"]] = relationship(
        back_populates="sheet",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    outgoing_candidates: Mapped[list["ColumnRelationshipCandidate"]] = relationship(
        primaryjoin="DatasetSheet.id == foreign(ColumnRelationshipCandidate.left_sheet_id)",
        back_populates="left_sheet",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    incoming_candidates: Mapped[list["ColumnRelationshipCandidate"]] = relationship(
        primaryjoin="DatasetSheet.id == foreign(ColumnRelationshipCandidate.right_sheet_id)",
        back_populates="right_sheet",
        passive_deletes=True,
    )


class ColumnProfile(Base):
    __tablename__ = "column_profiles"
    __table_args__ = (
        UniqueConstraint("sheet_id", "ordinal", name="uq_column_profiles_sheet_ordinal"),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("null_count >= 0 AND distinct_count >= 0", name="counts_nonnegative"),
        CheckConstraint(
            "null_ratio >= 0 AND null_ratio <= 1 AND distinct_ratio >= 0 AND distinct_ratio <= 1",
            name="ratios_range",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    sheet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("dataset_sheets.id", ondelete="CASCADE"),
        index=True,
    )
    source_name: Mapped[str] = mapped_column(String(255))
    ordinal: Mapped[int] = mapped_column(Integer)
    inferred_type: Mapped[str | None] = mapped_column(String(32))
    null_count: Mapped[int] = mapped_column(Integer)
    null_ratio: Mapped[float] = mapped_column(Float)
    distinct_count: Mapped[int] = mapped_column(Integer)
    distinct_ratio: Mapped[float] = mapped_column(Float)
    min_value: Mapped[str | None] = mapped_column(Text)
    max_value: Mapped[str | None] = mapped_column(Text)
    date_formats: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    currencies: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    sample_values: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    pattern_tags: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))

    sheet: Mapped[DatasetSheet] = relationship(back_populates="column_profiles")


class ColumnRelationshipCandidate(Base):
    """Value-overlap hint. Deleting the row does not drop a parent record."""

    __tablename__ = "column_relationship_candidates"
    __table_args__ = (
        ForeignKeyConstraint(
            ["left_sheet_id", "dataset_id"],
            ["dataset_sheets.id", "dataset_sheets.dataset_id"],
            name="fk_column_relationship_candidates_left_sheet_dataset",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["right_sheet_id", "dataset_id"],
            ["dataset_sheets.id", "dataset_sheets.dataset_id"],
            name="fk_column_relationship_candidates_right_sheet_dataset",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "left_sheet_id",
            "left_column",
            "right_sheet_id",
            "right_column",
            name="uq_column_relationship_candidates_columns",
        ),
        CheckConstraint("overlap_count >= 0", name="overlap_nonnegative"),
        CheckConstraint(_in("kind", CandidateKind), name="kind"),
        CheckConstraint(
            "left_coverage >= 0 AND left_coverage <= 1 AND right_coverage >= 0 AND right_coverage <= 1",
            name="coverage_range",
        ),
        {"comment": "Identifier overlap hints. These rows are not foreign keys."},
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    left_sheet_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    right_sheet_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    left_column: Mapped[str] = mapped_column(String(255))
    right_column: Mapped[str] = mapped_column(String(255))
    overlap_count: Mapped[int] = mapped_column(Integer)
    left_coverage: Mapped[float] = mapped_column(Float)
    right_coverage: Mapped[float] = mapped_column(Float)
    kind: Mapped[CandidateKind] = mapped_column(
        value_enum(CandidateKind, "candidate_kind"),
        server_default=text("'identifier_reference'"),
    )

    left_sheet: Mapped[DatasetSheet] = relationship(
        primaryjoin="foreign(ColumnRelationshipCandidate.left_sheet_id) == DatasetSheet.id",
        back_populates="outgoing_candidates",
    )
    right_sheet: Mapped[DatasetSheet] = relationship(
        primaryjoin="foreign(ColumnRelationshipCandidate.right_sheet_id) == DatasetSheet.id",
        back_populates="incoming_candidates",
    )


class ImportPreview(Base):
    __tablename__ = "import_previews"
    __table_args__ = (
        CheckConstraint("mapping_revision >= 0", name="mapping_revision_nonnegative"),
        CheckConstraint(
            "insert_count >= 0 AND update_count >= 0 AND unchanged_count >= 0 AND reject_count >= 0",
            name="counts_nonnegative",
        ),
        CheckConstraint(
            "blocking_count >= 0 AND warning_count >= 0",
            name="issue_counts_nonnegative",
        ),
        CheckConstraint("source_sha256 ~ '^[0-9a-fA-F]{64}$'", name="source_sha256"),
        CheckConstraint("content_hash ~ '^[0-9a-fA-F]{64}$'", name="content_hash"),
        UniqueConstraint("job_id", name="uq_import_previews_job"),
        UniqueConstraint(
            "id",
            "job_id",
            "workspace_id",
            "mapping_revision",
            "resolution_id",
            "mapping_profile_id",
            "schema_version_id",
            name="uq_import_previews_binding",
        ),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["import_jobs.id", "import_jobs.workspace_id"],
            name="fk_import_previews_job_workspace_import_jobs",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            [
                "resolution_id",
                "job_id",
                "workspace_id",
                "mapping_revision",
                "mapping_profile_id",
                "schema_version_id",
            ],
            [
                "relationship_resolutions.id",
                "relationship_resolutions.job_id",
                "relationship_resolutions.workspace_id",
                "relationship_resolutions.mapping_revision",
                "relationship_resolutions.mapping_profile_id",
                "relationship_resolutions.schema_version_id",
            ],
            name="fk_import_previews_resolution_binding",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("import_jobs.id", ondelete="CASCADE"),
        index=True,
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    mapping_revision: Mapped[int] = mapped_column(Integer)
    resolution_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    mapping_profile_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    schema_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    source_sha256: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    insert_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    update_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    unchanged_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    reject_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    blocking_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    warning_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    skipped_sheets: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[]'::jsonb"),
    )
    created_at: Mapped[datetime] = _created_at()

    job: Mapped[ImportJob] = relationship(
        back_populates="previews",
        foreign_keys="ImportPreview.job_id",
        primaryjoin="ImportPreview.job_id == ImportJob.id",
    )
    rows: Mapped[list["ImportPreviewRow"]] = relationship(
        back_populates="preview",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ImportPreviewRow(Base):
    __tablename__ = "import_preview_rows"
    __table_args__ = (
        CheckConstraint("source_row >= 0", name="source_row_nonnegative"),
        CheckConstraint(_in("proposed_action", PreviewAction), name="proposed_action"),
        CheckConstraint(_in("row_outcome", RowOutcome), name="row_outcome"),
        UniqueConstraint(
            "preview_id",
            "sheet_name",
            "source_row",
            name="uq_import_preview_rows_preview_sheet_row",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    preview_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("import_previews.id", ondelete="CASCADE"),
        index=True,
    )
    sheet_name: Mapped[str] = mapped_column(String(255))
    source_row: Mapped[int] = mapped_column(Integer)
    entity_type: Mapped[str | None] = mapped_column(String(64))
    source_identifier: Mapped[str | None] = mapped_column(String(255))
    proposed_action: Mapped[PreviewAction] = mapped_column(
        value_enum(PreviewAction, "preview_action")
    )
    row_outcome: Mapped[RowOutcome] = mapped_column(value_enum(RowOutcome, "row_outcome"))
    fields: Mapped[list] = mapped_column(JSONB)

    preview: Mapped[ImportPreview] = relationship(back_populates="rows")


class RelationshipResolution(Base):
    """One resolution pass for a confirmed mapping revision."""

    __tablename__ = "relationship_resolutions"
    __table_args__ = (
        UniqueConstraint(
            "job_id",
            "mapping_revision",
            name="uq_relationship_resolutions_job_revision",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_relationship_resolutions_id_workspace"),
        UniqueConstraint(
            "id",
            "mapping_revision",
            "job_id",
            "workspace_id",
            name="uq_relationship_resolutions_identity",
        ),
        UniqueConstraint(
            "id",
            "job_id",
            "workspace_id",
            "mapping_revision",
            "mapping_profile_id",
            "schema_version_id",
            name="uq_relationship_resolutions_binding",
        ),
        ForeignKeyConstraint(
            ["mapping_profile_id", "workspace_id", "schema_version_id"],
            [
                "mapping_profiles.id",
                "mapping_profiles.workspace_id",
                "mapping_profiles.schema_version_id",
            ],
            name="fk_relationship_resolutions_profile_schema",
            ondelete="RESTRICT",
        ),
        CheckConstraint("mapping_revision >= 1", name="mapping_revision_positive"),
        CheckConstraint(_in("scope", ResolutionScope), name="scope"),
        CheckConstraint(
            "resolved_count >= 0 AND missing_count >= 0 AND ambiguous_count >= 0 "
            "AND empty_count >= 0 AND target_absent_count >= 0 "
            "AND blocking_count >= 0 AND warning_count >= 0",
            name="counts_nonnegative",
        ),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["import_jobs.id", "import_jobs.workspace_id"],
            name="fk_relationship_resolutions_job_workspace_import_jobs",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["mapping_profile_id", "workspace_id"],
            ["mapping_profiles.id", "mapping_profiles.workspace_id"],
            name="fk_relationship_resolutions_profile_workspace_mapping_profiles",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    mapping_revision: Mapped[int] = mapped_column(Integer)
    mapping_profile_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    schema_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("schema_versions.id", ondelete="RESTRICT"),
        index=True,
    )
    scope: Mapped[ResolutionScope] = mapped_column(
        value_enum(ResolutionScope, "resolution_scope"),
        server_default=text("'dataset'"),
    )
    resolved_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    missing_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    ambiguous_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    empty_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    target_absent_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    blocking_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    warning_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    dependency_order: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    self_references: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    entity_cycles: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    blocked_entities: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = _created_at()

    job: Mapped[ImportJob] = relationship(back_populates="resolutions")
    schema_version: Mapped[SchemaVersion] = relationship()
    links: Mapped[list["RelationshipLink"]] = relationship(
        back_populates="resolution",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class RelationshipLink(Base):
    """One mapped reference cell, whether or not it resolved."""

    __tablename__ = "relationship_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resolution_id", "workspace_id"],
            ["relationship_resolutions.id", "relationship_resolutions.workspace_id"],
            name="fk_relationship_links_resolution_workspace",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "resolution_id",
            "sheet_name",
            "source_row",
            "canonical_field",
            name="uq_relationship_links_resolution_row_field",
        ),
        CheckConstraint("source_row >= 0", name="source_row_nonnegative"),
        CheckConstraint(_in("status", LinkStatus), name="status"),
        CheckConstraint("length(btrim(sheet_name)) > 0", name="sheet_name_present"),
        CheckConstraint("length(btrim(source_field)) > 0", name="source_field_present"),
        CheckConstraint("length(btrim(canonical_field)) > 0", name="canonical_field_present"),
        CheckConstraint("length(btrim(target_entity)) > 0", name="target_entity_present"),
        CheckConstraint(
            "("
            "status = 'resolved' AND target_sheet IS NOT NULL AND target_source_row IS NOT NULL "
            "AND target_source_identifier IS NOT NULL AND target_source_row >= 0 "
            "AND length(btrim(target_sheet)) > 0 AND length(btrim(target_source_identifier)) > 0"
            ") OR ("
            "status <> 'resolved' AND target_sheet IS NULL AND target_source_row IS NULL "
            "AND target_source_identifier IS NULL"
            ")",
            name="resolved_target",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    resolution_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    sheet_name: Mapped[str] = mapped_column(String(255))
    source_row: Mapped[int] = mapped_column(Integer)
    source_field: Mapped[str] = mapped_column(String(255))
    source_entity: Mapped[str | None] = mapped_column(String(64))
    source_identifier: Mapped[str | None] = mapped_column(String(255))
    canonical_field: Mapped[str] = mapped_column(String(64))
    target_entity: Mapped[str] = mapped_column(String(64))
    reference_value: Mapped[str] = mapped_column(Text)
    normalized_value: Mapped[str | None] = mapped_column(Text)
    status: Mapped[LinkStatus] = mapped_column(value_enum(LinkStatus, "link_status"))
    target_sheet: Mapped[str | None] = mapped_column(String(255))
    target_source_row: Mapped[int | None] = mapped_column(Integer)
    target_source_identifier: Mapped[str | None] = mapped_column(String(255))
    evidence: Mapped[dict | None] = mapped_column(JSONB)

    resolution: Mapped[RelationshipResolution] = relationship(back_populates="links")


class ImportIssue(Base):
    __tablename__ = "import_issues"
    __table_args__ = (
        CheckConstraint(_in("severity", IssueSeverity), name="severity"),
        CheckConstraint(_in("origin", IssueOrigin), name="origin"),
        CheckConstraint(
            "("
            "origin = 'relationship_resolution' AND resolution_id IS NOT NULL "
            "AND mapping_revision IS NOT NULL AND workspace_id IS NOT NULL"
            ") OR ("
            "origin = 'ingestion' AND resolution_id IS NULL AND workspace_id IS NOT NULL"
            ")",
            name="origin_ownership",
        ),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["import_jobs.id", "import_jobs.workspace_id"],
            name="fk_import_issues_job_workspace",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["resolution_id", "mapping_revision", "job_id", "workspace_id"],
            [
                "relationship_resolutions.id",
                "relationship_resolutions.mapping_revision",
                "relationship_resolutions.job_id",
                "relationship_resolutions.workspace_id",
            ],
            name="fk_import_issues_resolution_ownership",
            ondelete="CASCADE",
        ),
        Index("ix_import_issues_job_severity", "job_id", "severity"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("import_jobs.id", ondelete="CASCADE"),
        index=True,
    )
    severity: Mapped[IssueSeverity] = mapped_column(value_enum(IssueSeverity, "issue_severity"))
    sheet_name: Mapped[str | None] = mapped_column(String(255))
    source_row: Mapped[int | None] = mapped_column(Integer)
    field_name: Mapped[str | None] = mapped_column(String(255))
    code: Mapped[str] = mapped_column(String(80))
    message: Mapped[str] = mapped_column(Text)
    origin: Mapped[IssueOrigin] = mapped_column(value_enum(IssueOrigin, "issue_origin"))
    resolution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    mapping_revision: Mapped[int | None] = mapped_column(Integer)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_entity: Mapped[str | None] = mapped_column(String(64))
    target_identifier: Mapped[str | None] = mapped_column(String(255))

    job: Mapped[ImportJob] = relationship(
        back_populates="issues",
        foreign_keys="ImportIssue.job_id",
        primaryjoin="ImportIssue.job_id == ImportJob.id",
    )


class ImportProvenance(Base):
    __tablename__ = "import_provenance"
    __table_args__ = (
        CheckConstraint("source_row >= 0", name="source_row_nonnegative"),
        CheckConstraint("mapping_revision >= 1", name="mapping_revision_positive"),
        CheckConstraint(_in("action", ProvenanceAction), name="action"),
        CheckConstraint(
            "previous_hash IS NULL OR previous_hash ~ '^[0-9a-fA-F]{64}$'",
            name="previous_hash_sha256",
        ),
        CheckConstraint(
            "new_hash IS NULL OR new_hash ~ '^[0-9a-fA-F]{64}$'",
            name="new_hash_sha256",
        ),
        UniqueConstraint(
            "job_id",
            "entity_type",
            "source_sheet",
            "source_row",
            name="uq_import_provenance_job_source_row",
        ),
        Index(
            "ix_import_provenance_job_entity_identifier",
            "job_id",
            "entity_type",
            "source_identifier",
        ),
        Index(
            "uq_import_provenance_entity_row",
            "entity_type",
            "canonical_row_id",
            unique=True,
            postgresql_where=text("canonical_row_id IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["import_jobs.id", "import_jobs.workspace_id"],
            name="fk_import_provenance_job_workspace",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["mapping_profile_id", "workspace_id", "schema_version_id"],
            [
                "mapping_profiles.id",
                "mapping_profiles.workspace_id",
                "mapping_profiles.schema_version_id",
            ],
            name="fk_import_provenance_profile_schema",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "resolution_id",
                "job_id",
                "workspace_id",
                "mapping_revision",
                "mapping_profile_id",
                "schema_version_id",
            ],
            [
                "relationship_resolutions.id",
                "relationship_resolutions.job_id",
                "relationship_resolutions.workspace_id",
                "relationship_resolutions.mapping_revision",
                "relationship_resolutions.mapping_profile_id",
                "relationship_resolutions.schema_version_id",
            ],
            name="fk_import_provenance_resolution_binding",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "preview_id",
                "job_id",
                "workspace_id",
                "mapping_revision",
                "resolution_id",
                "mapping_profile_id",
                "schema_version_id",
            ],
            [
                "import_previews.id",
                "import_previews.job_id",
                "import_previews.workspace_id",
                "import_previews.mapping_revision",
                "import_previews.resolution_id",
                "import_previews.mapping_profile_id",
                "import_previews.schema_version_id",
            ],
            name="fk_import_provenance_preview_binding",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    entity_type: Mapped[str] = mapped_column(String(64))
    canonical_row_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        comment="Operational row id. Polymorphic on purpose, so it has no foreign key.",
    )
    source_sheet: Mapped[str] = mapped_column(String(255))
    source_row: Mapped[int] = mapped_column(Integer)
    source_identifier: Mapped[str] = mapped_column(String(255))
    action: Mapped[ProvenanceAction] = mapped_column(
        value_enum(ProvenanceAction, "provenance_action")
    )
    previous_hash: Mapped[str | None] = mapped_column(String(64))
    new_hash: Mapped[str | None] = mapped_column(String(64))
    mapping_profile_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    mapping_revision: Mapped[int] = mapped_column(Integer)
    schema_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    resolution_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    preview_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    imported_at: Mapped[datetime] = _created_at()
    field_sources: Mapped[list] = mapped_column(JSONB, nullable=False)

    job: Mapped[ImportJob] = relationship(
        back_populates="provenance",
        foreign_keys="ImportProvenance.job_id",
        primaryjoin="ImportProvenance.job_id == ImportJob.id",
    )


class MappingAssistRun(Base):
    """One explicit assist attempt. Rows are inserted and then left unchanged."""

    __tablename__ = "mapping_assist_runs"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_mapping_assist_runs_id_workspace"),
        UniqueConstraint(
            "id",
            "job_id",
            "workspace_id",
            name="uq_mapping_assist_runs_id_job_workspace",
        ),
        UniqueConstraint("job_id", "attempt_number", name="uq_mapping_assist_runs_job_attempt"),
        ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_mapping_assist_runs_workspace",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["import_jobs.id", "import_jobs.workspace_id"],
            name="fk_mapping_assist_runs_job_workspace",
            ondelete="CASCADE",
        ),
        CheckConstraint("attempt_number >= 1", name="attempt_positive"),
        CheckConstraint("context_sha256 ~ '^[0-9a-fA-F]{64}$'", name="context_sha256"),
        CheckConstraint(
            "structural_fingerprint ~ '^[0-9a-fA-F]{64}$'",
            name="structural_fingerprint",
        ),
        CheckConstraint("length(btrim(schema_version)) > 0", name="schema_version_present"),
        CheckConstraint(
            "(saved_profile_id IS NULL AND saved_profile_version IS NULL) "
            "OR (saved_profile_id IS NOT NULL AND saved_profile_version IS NOT NULL AND saved_profile_version >= 1)",
            name="saved_profile_pair",
        ),
        CheckConstraint("length(btrim(provider)) > 0", name="provider_present"),
        CheckConstraint("length(btrim(prompt_version)) > 0", name="prompt_version_present"),
        CheckConstraint(_in("status", AssistRunStatus), name="status"),
        CheckConstraint(
            "(status = 'completed' AND failure_code IS NULL) "
            "OR (status = 'fallback' AND failure_code IS NOT NULL AND length(btrim(failure_code)) > 0)",
            name="failure_code",
        ),
        CheckConstraint(
            "eligible_count >= 0 AND suggestion_count >= 0 AND dropped_count >= 0",
            name="counts_nonnegative",
        ),
        CheckConstraint(
            "(prompt_tokens IS NULL OR prompt_tokens >= 0) "
            "AND (completion_tokens IS NULL OR completion_tokens >= 0) "
            "AND (total_tokens IS NULL OR total_tokens >= 0)",
            name="tokens_nonnegative",
        ),
        CheckConstraint(
            "completion_sha256 IS NULL OR completion_sha256 ~ '^[0-9a-fA-F]{64}$'",
            name="completion_sha256",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    attempt_number: Mapped[int] = mapped_column(Integer)
    context_document: Mapped[dict] = mapped_column(JSONB)
    context_sha256: Mapped[str] = mapped_column(String(64))
    schema_version: Mapped[str] = mapped_column(String(32))
    structural_fingerprint: Mapped[str] = mapped_column(String(64))
    saved_profile_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    saved_profile_version: Mapped[int | None] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(128))
    prompt_version: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    eligible_count: Mapped[int] = mapped_column(Integer)
    suggestion_count: Mapped[int] = mapped_column(Integer)
    dropped_count: Mapped[int] = mapped_column(Integer)
    openai_completion_id: Mapped[str | None] = mapped_column(String(128))
    openai_response_model: Mapped[str | None] = mapped_column(String(128))
    openai_system_fingerprint: Mapped[str | None] = mapped_column(String(128))
    service_tier: Mapped[str | None] = mapped_column(String(32))
    finish_reason: Mapped[str | None] = mapped_column(String(32))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    total_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()


class MappingAssistSuggestion(Base):
    """One validated primary proposal. Alternatives stay in ``alternatives``."""

    __tablename__ = "mapping_assist_suggestions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "job_id", "workspace_id"],
            [
                "mapping_assist_runs.id",
                "mapping_assist_runs.job_id",
                "mapping_assist_runs.workspace_id",
            ],
            name="fk_mapping_assist_suggestions_run_ownership",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "run_id",
            "sheet_name",
            "source_field",
            name="uq_mapping_assist_suggestions_run_column",
        ),
        CheckConstraint("length(btrim(sheet_name)) > 0", name="sheet_present"),
        CheckConstraint("length(btrim(source_field)) > 0", name="source_present"),
        CheckConstraint("length(btrim(canonical_entity)) > 0", name="entity_present"),
        CheckConstraint("length(btrim(canonical_field)) > 0", name="field_present"),
        CheckConstraint("suggestion_kind IN ('map', 'review')", name="kind"),
        CheckConstraint("disposition IN ('map', 'custom')", name="disposition"),
        CheckConstraint("relay_rank >= 0 AND relay_rank <= 1", name="relay_rank"),
        CheckConstraint(
            "model_confidence >= 0 AND model_confidence <= 1",
            name="model_confidence",
        ),
        CheckConstraint("review_required IS TRUE", name="review_required"),
        CheckConstraint(
            "type_fit IN ('unknown', 'compatible', 'conflict')",
            name="type_fit",
        ),
        CheckConstraint(
            "column_context_sha256 ~ '^[0-9a-fA-F]{64}$'",
            name="context_sha256",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    sheet_name: Mapped[str] = mapped_column(String(255))
    source_field: Mapped[str] = mapped_column(String(255))
    canonical_entity: Mapped[str] = mapped_column(String(64))
    canonical_field: Mapped[str] = mapped_column(String(64))
    suggestion_kind: Mapped[str] = mapped_column(String(16))
    disposition: Mapped[str] = mapped_column(String(16))
    relay_rank: Mapped[float] = mapped_column(Float)
    model_confidence: Mapped[float] = mapped_column(Float)
    review_required: Mapped[bool] = mapped_column(Boolean)
    type_fit: Mapped[str] = mapped_column(String(16))
    explanation: Mapped[list] = mapped_column(JSONB)
    alternatives: Mapped[list] = mapped_column(JSONB)
    conflicts_with: Mapped[list | None] = mapped_column(JSONB)
    column_context_sha256: Mapped[str] = mapped_column(String(64))


_NM_LOW_ENTITY = literal_column("LEAST(source_entity, target_entity)")
_NM_LOW_FIELD = literal_column(
    "(CASE "
    "WHEN source_entity < target_entity THEN source_field "
    "WHEN target_entity < source_entity THEN target_field "
    "ELSE LEAST(source_field, target_field) "
    "END)"
)
_NM_HIGH_ENTITY = literal_column("GREATEST(source_entity, target_entity)")
_NM_HIGH_FIELD = literal_column(
    "(CASE "
    "WHEN source_entity > target_entity THEN source_field "
    "WHEN target_entity > source_entity THEN target_field "
    "ELSE GREATEST(source_field, target_field) "
    "END)"
)


class ImportRelationshipDetection(Base):
    """One explicit detection pass for a confirmed mapping revision."""

    __tablename__ = "import_relationship_detections"
    __table_args__ = (
        UniqueConstraint(
            "job_id",
            "mapping_revision",
            name="uq_import_relationship_detections_job_revision",
        ),
        UniqueConstraint(
            "job_id",
            "workspace_id",
            "mapping_revision",
            name="uq_import_relationship_detections_job_workspace_revision",
        ),
        CheckConstraint("mapping_revision >= 1", name="mapping_revision_positive"),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["import_jobs.id", "import_jobs.workspace_id"],
            name="fk_import_relationship_detections_job_workspace_import_jobs",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    mapping_revision: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    job: Mapped[ImportJob] = relationship(back_populates="relationship_detections")
    definitions: Mapped[list["ImportRelationshipDefinition"]] = relationship(
        back_populates="detection",
        passive_deletes=True,
        overlaps="job,relationship_definitions",
    )


class ImportRelationshipDefinition(Base):
    """One persisted relationship arrow for a mapping revision.

    A foreign-key identity is stored once. An N:M parent adopts that row
    instead of inserting a second copy. ``fk_entity`` matching the parent's
    ``junction_entity`` is a service rule: a check constraint cannot see the
    parent row.
    """

    __tablename__ = "import_relationship_definitions"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "workspace_id",
            name="uq_import_relationship_definitions_id_workspace",
        ),
        CheckConstraint("mapping_revision >= 1", name="mapping_revision_positive"),
        CheckConstraint(_in("role", RelationshipDefinitionRole), name="role"),
        CheckConstraint(_in("cardinality", RelationshipCardinality), name="cardinality"),
        CheckConstraint(_in("status", RelationshipDefinitionStatus), name="status"),
        CheckConstraint(_in("origin", RelationshipDefinitionOrigin), name="origin"),
        CheckConstraint(_in("dangling", RelationshipDangling), name="dangling"),
        CheckConstraint(
            "confirmed_by IS NULL OR " + _in("confirmed_by", RelationshipConfirmation),
            name="confirmed_by",
        ),
        CheckConstraint("length(btrim(source_entity)) > 0", name="source_entity_present"),
        CheckConstraint("length(btrim(source_field)) > 0", name="source_field_present"),
        CheckConstraint("length(btrim(target_entity)) > 0", name="target_entity_present"),
        CheckConstraint("length(btrim(target_field)) > 0", name="target_field_present"),
        CheckConstraint(
            "(status = 'suggested') = review_required",
            name="review_matches_status",
        ),
        CheckConstraint(
            "status <> 'trusted' OR ("
            "origin = 'registry' AND confirmed_by = 'system' "
            "AND user_modified = false AND review_required = false"
            ")",
            name="trusted",
        ),
        CheckConstraint(
            "status NOT IN ('approved', 'rejected') OR confirmed_by = 'user'",
            name="human_decision",
        ),
        CheckConstraint(
            "status <> 'suggested' OR (confirmed_by IS NULL AND review_required = true)",
            name="suggested",
        ),
        CheckConstraint(
            "role <> 'direct' OR ("
            "parent_definition_id IS NULL AND prior_direct IS NULL "
            "AND junction_entity IS NULL "
            "AND cardinality IN ('one_to_one', 'many_to_one', 'one_to_many')"
            ")",
            name="direct_role",
        ),
        CheckConstraint(
            "role <> 'many_to_many' OR ("
            "cardinality = 'many_to_many' AND junction_entity IS NOT NULL "
            "AND length(btrim(junction_entity)) > 0 "
            "AND parent_definition_id IS NULL AND prior_direct IS NULL "
            "AND origin = 'user' AND status <> 'trusted' "
            "AND fk_entity IS NULL AND fk_field IS NULL "
            "AND referenced_entity IS NULL AND referenced_field IS NULL"
            ")",
            name="many_to_many_role",
        ),
        CheckConstraint(
            "role <> 'junction_fk' OR ("
            "cardinality = 'many_to_one' AND parent_definition_id IS NOT NULL "
            "AND prior_direct IS NOT NULL AND junction_entity IS NULL "
            "AND status IN ('trusted', 'approved') "
            "AND fk_entity IS NOT NULL AND fk_field IS NOT NULL "
            "AND referenced_entity IS NOT NULL AND referenced_field IS NOT NULL"
            ")",
            name="junction_fk_role",
        ),
        CheckConstraint(
            "("
            "cardinality IN ('many_to_one', 'one_to_one') "
            "AND fk_entity = source_entity AND fk_field = source_field "
            "AND referenced_entity = target_entity AND referenced_field = target_field"
            ") OR ("
            "cardinality = 'one_to_many' "
            "AND fk_entity = target_entity AND fk_field = target_field "
            "AND referenced_entity = source_entity AND referenced_field = source_field"
            ") OR ("
            "cardinality = 'many_to_many' "
            "AND fk_entity IS NULL AND fk_field IS NULL "
            "AND referenced_entity IS NULL AND referenced_field IS NULL"
            ")",
            name="fk_direction",
        ),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["import_jobs.id", "import_jobs.workspace_id"],
            name="fk_import_relationship_definitions_job_workspace_import_jobs",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["job_id", "workspace_id", "mapping_revision"],
            [
                "import_relationship_detections.job_id",
                "import_relationship_detections.workspace_id",
                "import_relationship_detections.mapping_revision",
            ],
            name="fk_import_relationship_definitions_detection_revision",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["parent_definition_id", "workspace_id"],
            [
                "import_relationship_definitions.id",
                "import_relationship_definitions.workspace_id",
            ],
            name="fk_import_relationship_definitions_parent_workspace",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "uq_import_relationship_definitions_fk",
            "job_id",
            "mapping_revision",
            "fk_entity",
            "fk_field",
            "referenced_entity",
            "referenced_field",
            unique=True,
            postgresql_where=text("fk_entity IS NOT NULL"),
        ),
        Index(
            "uq_import_relationship_definitions_nm_undirected",
            "job_id",
            "mapping_revision",
            "junction_entity",
            _NM_LOW_ENTITY,
            _NM_LOW_FIELD,
            _NM_HIGH_ENTITY,
            _NM_HIGH_FIELD,
            unique=True,
            postgresql_where=text("role = 'many_to_many'"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    mapping_revision: Mapped[int] = mapped_column(Integer)
    role: Mapped[RelationshipDefinitionRole] = mapped_column(
        value_enum(RelationshipDefinitionRole, "relationship_definition_role")
    )
    source_entity: Mapped[str] = mapped_column(String(64))
    source_field: Mapped[str] = mapped_column(String(64))
    target_entity: Mapped[str] = mapped_column(String(64))
    target_field: Mapped[str] = mapped_column(String(64))
    cardinality: Mapped[RelationshipCardinality] = mapped_column(
        value_enum(RelationshipCardinality, "relationship_cardinality")
    )
    fk_entity: Mapped[str | None] = mapped_column(String(64))
    fk_field: Mapped[str | None] = mapped_column(String(64))
    referenced_entity: Mapped[str | None] = mapped_column(String(64))
    referenced_field: Mapped[str | None] = mapped_column(String(64))
    dangling: Mapped[RelationshipDangling] = mapped_column(
        value_enum(RelationshipDangling, "relationship_dangling")
    )
    status: Mapped[RelationshipDefinitionStatus] = mapped_column(
        value_enum(RelationshipDefinitionStatus, "relationship_definition_status")
    )
    origin: Mapped[RelationshipDefinitionOrigin] = mapped_column(
        value_enum(RelationshipDefinitionOrigin, "relationship_definition_origin")
    )
    review_required: Mapped[bool] = mapped_column(Boolean)
    user_modified: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    confirmed_by: Mapped[RelationshipConfirmation | None] = mapped_column(
        value_enum(RelationshipConfirmation, "relationship_confirmation"),
        nullable=True,
    )
    junction_entity: Mapped[str | None] = mapped_column(String(64))
    parent_definition_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # Python None is SQL NULL. JSON null would fail the direct-role IS NULL check.
    prior_direct: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    evidence: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    validation: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("""'{"valid": true, "issues": []}'::jsonb"""),
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    job: Mapped[ImportJob] = relationship(
        back_populates="relationship_definitions",
        foreign_keys=[job_id],
        overlaps="definitions,detection",
    )
    detection: Mapped[ImportRelationshipDetection] = relationship(
        back_populates="definitions",
        foreign_keys=[job_id, workspace_id, mapping_revision],
        overlaps="job,relationship_definitions",
    )
    parent: Mapped["ImportRelationshipDefinition | None"] = relationship(
        remote_side="ImportRelationshipDefinition.id",
        back_populates="legs",
        foreign_keys=[parent_definition_id],
    )
    legs: Mapped[list["ImportRelationshipDefinition"]] = relationship(
        back_populates="parent",
        foreign_keys=[parent_definition_id],
        passive_deletes=True,
    )
