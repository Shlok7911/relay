"""Ingestion metadata tables.

These rows describe uploads, profiles, previews, and provenance. They do not
store employees, invoices, or other company records. Candidates are overlap
hints, not foreign keys. ``canonical_row_id`` is recorded without a foreign
key until the operational tables exist.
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
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from relay.models.base import Base
from relay.models.enums import (
    CandidateKind,
    FieldDisposition,
    ImportJobStatus,
    IssueSeverity,
    MappingOrigin,
    MappingProfileStatus,
    PreviewAction,
    ProvenanceAction,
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
    created_at: Mapped[datetime] = _created_at()

    workspace: Mapped[Workspace] = relationship(back_populates="mapping_profiles")
    schema_version: Mapped[SchemaVersion] = relationship(back_populates="mapping_profiles")
    field_mappings: Mapped[list["FieldMapping"]] = relationship(
        back_populates="profile",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    jobs: Mapped[list["ImportJob"]] = relationship(back_populates="mapping_profile")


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
    mapping_profile: Mapped[MappingProfile | None] = relationship(back_populates="jobs")
    dataset: Mapped["UploadedDataset | None"] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    previews: Mapped[list["ImportPreview"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    issues: Mapped[list["ImportIssue"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    provenance: Mapped[list["ImportProvenance"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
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
        foreign_keys="ColumnRelationshipCandidate.left_sheet_id",
        back_populates="left_sheet",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    incoming_candidates: Mapped[list["ColumnRelationshipCandidate"]] = relationship(
        foreign_keys="ColumnRelationshipCandidate.right_sheet_id",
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
        CheckConstraint("overlap_count >= 0", name="overlap_nonnegative"),
        CheckConstraint(_in("kind", CandidateKind), name="kind"),
        CheckConstraint(
            "left_coverage >= 0 AND left_coverage <= 1 AND right_coverage >= 0 AND right_coverage <= 1",
            name="coverage_range",
        ),
        {"comment": "Identifier overlap hints. These rows are not foreign keys."},
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    left_sheet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("dataset_sheets.id", ondelete="CASCADE"),
        index=True,
    )
    right_sheet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("dataset_sheets.id", ondelete="CASCADE"),
        index=True,
    )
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
        foreign_keys=[left_sheet_id],
        back_populates="outgoing_candidates",
    )
    right_sheet: Mapped[DatasetSheet] = relationship(
        foreign_keys=[right_sheet_id],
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
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("import_jobs.id", ondelete="CASCADE"),
        index=True,
    )
    mapping_revision: Mapped[int] = mapped_column(Integer)
    insert_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    update_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    unchanged_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    reject_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_at: Mapped[datetime] = _created_at()

    job: Mapped[ImportJob] = relationship(back_populates="previews")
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


class ImportIssue(Base):
    __tablename__ = "import_issues"
    __table_args__ = (CheckConstraint(_in("severity", IssueSeverity), name="severity"),)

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

    job: Mapped[ImportJob] = relationship(back_populates="issues")


class ImportProvenance(Base):
    __tablename__ = "import_provenance"
    __table_args__ = (
        CheckConstraint("source_row >= 0", name="source_row_nonnegative"),
        CheckConstraint(_in("action", ProvenanceAction), name="action"),
        CheckConstraint(
            "previous_hash IS NULL OR previous_hash ~ '^[0-9a-fA-F]{64}$'",
            name="previous_hash_sha256",
        ),
        CheckConstraint(
            "new_hash IS NULL OR new_hash ~ '^[0-9a-fA-F]{64}$'",
            name="new_hash_sha256",
        ),
        Index(
            "ix_import_provenance_job_entity_identifier",
            "job_id",
            "entity_type",
            "source_identifier",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("import_jobs.id", ondelete="CASCADE"),
    )
    entity_type: Mapped[str] = mapped_column(String(64))
    canonical_row_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        comment="Operational row id. No foreign key until entity tables exist.",
    )
    source_sheet: Mapped[str] = mapped_column(String(255))
    source_row: Mapped[int] = mapped_column(Integer)
    source_identifier: Mapped[str] = mapped_column(String(255))
    action: Mapped[ProvenanceAction] = mapped_column(
        value_enum(ProvenanceAction, "provenance_action")
    )
    previous_hash: Mapped[str | None] = mapped_column(String(64))
    new_hash: Mapped[str | None] = mapped_column(String(64))

    job: Mapped[ImportJob] = relationship(back_populates="provenance")
