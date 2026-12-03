"""Persist relationship resolution snapshots and issue ownership.

Revision ID: 0004_relationship_resolution
Revises: 0003_profile_structure
Create Date: 2026-12-02

A relationship issue must cite the same snapshot, revision, job, and
workspace. Deleting that snapshot cascades to those issues. Ingestion
diagnostics keep a null resolution id and stay in place.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_relationship_resolution"
down_revision: str | Sequence[str] | None = "0003_profile_structure"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE import_jobs ADD CONSTRAINT uq_import_jobs_id_workspace UNIQUE (id, workspace_id)",
    """CREATE TABLE relationship_resolutions (
	id UUID NOT NULL,
	job_id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	mapping_revision INTEGER NOT NULL,
	mapping_profile_id UUID NOT NULL,
	schema_version_id UUID NOT NULL,
	scope VARCHAR(32) DEFAULT 'dataset' NOT NULL,
	resolved_count INTEGER DEFAULT 0 NOT NULL,
	missing_count INTEGER DEFAULT 0 NOT NULL,
	ambiguous_count INTEGER DEFAULT 0 NOT NULL,
	empty_count INTEGER DEFAULT 0 NOT NULL,
	target_absent_count INTEGER DEFAULT 0 NOT NULL,
	blocking_count INTEGER DEFAULT 0 NOT NULL,
	warning_count INTEGER DEFAULT 0 NOT NULL,
	dependency_order JSONB DEFAULT '[]'::jsonb NOT NULL,
	self_references JSONB DEFAULT '[]'::jsonb NOT NULL,
	entity_cycles JSONB DEFAULT '[]'::jsonb NOT NULL,
	blocked_entities JSONB DEFAULT '[]'::jsonb NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_relationship_resolutions PRIMARY KEY (id),
	CONSTRAINT uq_relationship_resolutions_job_revision UNIQUE (job_id, mapping_revision),
	CONSTRAINT uq_relationship_resolutions_id_workspace UNIQUE (id, workspace_id),
	CONSTRAINT uq_relationship_resolutions_identity UNIQUE (id, mapping_revision, job_id, workspace_id),
	CONSTRAINT ck_relationship_resolutions_mapping_revision_positive CHECK (mapping_revision >= 1),
	CONSTRAINT ck_relationship_resolutions_scope CHECK (scope IN ('dataset')),
	CONSTRAINT ck_relationship_resolutions_counts_nonnegative CHECK (resolved_count >= 0 AND missing_count >= 0 AND ambiguous_count >= 0 AND empty_count >= 0 AND target_absent_count >= 0 AND blocking_count >= 0 AND warning_count >= 0),
	CONSTRAINT fk_relationship_resolutions_job_workspace_import_jobs FOREIGN KEY(job_id, workspace_id) REFERENCES import_jobs (id, workspace_id) ON DELETE CASCADE,
	CONSTRAINT fk_relationship_resolutions_profile_workspace_mapping_profiles FOREIGN KEY(mapping_profile_id, workspace_id) REFERENCES mapping_profiles (id, workspace_id) ON DELETE RESTRICT,
	CONSTRAINT fk_relationship_resolutions_schema_version_id_schema_versions FOREIGN KEY(schema_version_id) REFERENCES schema_versions (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_relationship_resolutions_mapping_profile_id ON relationship_resolutions (mapping_profile_id)",
    "CREATE INDEX ix_relationship_resolutions_schema_version_id ON relationship_resolutions (schema_version_id)",
    """CREATE TABLE relationship_links (
	id UUID NOT NULL,
	resolution_id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	sheet_name VARCHAR(255) NOT NULL,
	source_row INTEGER NOT NULL,
	source_field VARCHAR(255) NOT NULL,
	source_entity VARCHAR(64),
	source_identifier VARCHAR(255),
	canonical_field VARCHAR(64) NOT NULL,
	target_entity VARCHAR(64) NOT NULL,
	reference_value TEXT NOT NULL,
	normalized_value TEXT,
	status VARCHAR(32) NOT NULL,
	target_sheet VARCHAR(255),
	target_source_row INTEGER,
	target_source_identifier VARCHAR(255),
	evidence JSONB,
	CONSTRAINT pk_relationship_links PRIMARY KEY (id),
	CONSTRAINT fk_relationship_links_resolution_workspace FOREIGN KEY(resolution_id, workspace_id) REFERENCES relationship_resolutions (id, workspace_id) ON DELETE CASCADE,
	CONSTRAINT uq_relationship_links_resolution_row_field UNIQUE (resolution_id, sheet_name, source_row, canonical_field),
	CONSTRAINT ck_relationship_links_source_row_nonnegative CHECK (source_row >= 0),
	CONSTRAINT ck_relationship_links_status CHECK (status IN ('resolved', 'missing', 'ambiguous', 'empty', 'target_absent')),
	CONSTRAINT ck_relationship_links_sheet_name_present CHECK (length(btrim(sheet_name)) > 0),
	CONSTRAINT ck_relationship_links_source_field_present CHECK (length(btrim(source_field)) > 0),
	CONSTRAINT ck_relationship_links_canonical_field_present CHECK (length(btrim(canonical_field)) > 0),
	CONSTRAINT ck_relationship_links_target_entity_present CHECK (length(btrim(target_entity)) > 0),
	CONSTRAINT ck_relationship_links_resolved_target CHECK ((status = 'resolved' AND target_sheet IS NOT NULL AND target_source_row IS NOT NULL AND target_source_identifier IS NOT NULL AND target_source_row >= 0 AND length(btrim(target_sheet)) > 0 AND length(btrim(target_source_identifier)) > 0) OR (status <> 'resolved' AND target_sheet IS NULL AND target_source_row IS NULL AND target_source_identifier IS NULL))
)""",
    "ALTER TABLE import_issues ADD COLUMN origin VARCHAR(32)",
    "UPDATE import_issues SET origin = 'ingestion' WHERE origin IS NULL",
    "ALTER TABLE import_issues ALTER COLUMN origin SET NOT NULL",
    "ALTER TABLE import_issues ADD COLUMN resolution_id UUID",
    "ALTER TABLE import_issues ADD COLUMN mapping_revision INTEGER",
    "ALTER TABLE import_issues ADD COLUMN workspace_id UUID",
    "ALTER TABLE import_issues ADD COLUMN target_entity VARCHAR(64)",
    "ALTER TABLE import_issues ADD COLUMN target_identifier VARCHAR(255)",
    "ALTER TABLE import_issues ADD CONSTRAINT ck_import_issues_origin CHECK (origin IN ('relationship_resolution', 'ingestion'))",
    "ALTER TABLE import_issues ADD CONSTRAINT ck_import_issues_origin_ownership CHECK ((origin = 'relationship_resolution' AND resolution_id IS NOT NULL AND mapping_revision IS NOT NULL AND workspace_id IS NOT NULL) OR (origin = 'ingestion' AND resolution_id IS NULL))",
    "ALTER TABLE import_issues ADD CONSTRAINT fk_import_issues_resolution_ownership FOREIGN KEY (resolution_id, mapping_revision, job_id, workspace_id) REFERENCES relationship_resolutions (id, mapping_revision, job_id, workspace_id) ON DELETE CASCADE",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE import_issues DROP CONSTRAINT IF EXISTS fk_import_issues_resolution_ownership",
    "ALTER TABLE import_issues DROP CONSTRAINT IF EXISTS ck_import_issues_origin_ownership",
    "ALTER TABLE import_issues DROP CONSTRAINT IF EXISTS ck_import_issues_origin",
    "ALTER TABLE import_issues DROP COLUMN IF EXISTS target_identifier",
    "ALTER TABLE import_issues DROP COLUMN IF EXISTS target_entity",
    "ALTER TABLE import_issues DROP COLUMN IF EXISTS workspace_id",
    "ALTER TABLE import_issues DROP COLUMN IF EXISTS mapping_revision",
    "ALTER TABLE import_issues DROP COLUMN IF EXISTS resolution_id",
    "ALTER TABLE import_issues DROP COLUMN IF EXISTS origin",
    "DROP TABLE IF EXISTS relationship_links",
    "DROP TABLE IF EXISTS relationship_resolutions",
    "ALTER TABLE import_jobs DROP CONSTRAINT IF EXISTS uq_import_jobs_id_workspace",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
