"""Persist relationship detections and editable relationship definitions.

Revision ID: 0007_relationship_definitions
Revises: 0006_mapping_assist
Create Date: 2026-12-09

Definitions reference a detection row for the same job, workspace, and
mapping revision. The parent foreign key is deferred and does not cascade,
so removing an N:M parent cannot delete an adopted junction leg. Upgrade
does not backfill existing jobs.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_relationship_definitions"
down_revision: str | Sequence[str] | None = "0006_mapping_assist"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE import_relationship_detections (
	id UUID NOT NULL, 
	job_id UUID NOT NULL, 
	workspace_id UUID NOT NULL, 
	mapping_revision INTEGER NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_import_relationship_detections PRIMARY KEY (id), 
	CONSTRAINT uq_import_relationship_detections_job_revision UNIQUE (job_id, mapping_revision), 
	CONSTRAINT uq_import_relationship_detections_job_workspace_revision UNIQUE (job_id, workspace_id, mapping_revision), 
	CONSTRAINT ck_import_relationship_detections_mapping_revision_positive CHECK (mapping_revision >= 1), 
	CONSTRAINT fk_import_relationship_detections_job_workspace_import_jobs FOREIGN KEY(job_id, workspace_id) REFERENCES import_jobs (id, workspace_id) ON DELETE CASCADE
)""",
    """CREATE TABLE import_relationship_definitions (
	id UUID NOT NULL, 
	job_id UUID NOT NULL, 
	workspace_id UUID NOT NULL, 
	mapping_revision INTEGER NOT NULL, 
	role VARCHAR(32) NOT NULL, 
	source_entity VARCHAR(64) NOT NULL, 
	source_field VARCHAR(64) NOT NULL, 
	target_entity VARCHAR(64) NOT NULL, 
	target_field VARCHAR(64) NOT NULL, 
	cardinality VARCHAR(32) NOT NULL, 
	fk_entity VARCHAR(64), 
	fk_field VARCHAR(64), 
	referenced_entity VARCHAR(64), 
	referenced_field VARCHAR(64), 
	dangling VARCHAR(32) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	origin VARCHAR(32) NOT NULL, 
	review_required BOOLEAN NOT NULL, 
	user_modified BOOLEAN DEFAULT false NOT NULL, 
	confirmed_by VARCHAR(32), 
	junction_entity VARCHAR(64), 
	parent_definition_id UUID, 
	prior_direct JSONB, 
	evidence JSONB DEFAULT '{}'::jsonb NOT NULL, 
	validation JSONB DEFAULT '{"valid": true, "issues": []}'::jsonb NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_import_relationship_definitions PRIMARY KEY (id), 
	CONSTRAINT uq_import_relationship_definitions_id_workspace UNIQUE (id, workspace_id), 
	CONSTRAINT ck_import_relationship_definitions_mapping_revision_positive CHECK (mapping_revision >= 1), 
	CONSTRAINT ck_import_relationship_definitions_role CHECK (role IN ('direct', 'many_to_many', 'junction_fk')), 
	CONSTRAINT ck_import_relationship_definitions_cardinality CHECK (cardinality IN ('one_to_one', 'many_to_one', 'one_to_many', 'many_to_many')), 
	CONSTRAINT ck_import_relationship_definitions_status CHECK (status IN ('suggested', 'trusted', 'approved', 'rejected')), 
	CONSTRAINT ck_import_relationship_definitions_origin CHECK (origin IN ('registry', 'profile', 'user')), 
	CONSTRAINT ck_import_relationship_definitions_dangling CHECK (dangling IN ('error', 'warning')), 
	CONSTRAINT ck_import_relationship_definitions_confirmed_by CHECK (confirmed_by IS NULL OR confirmed_by IN ('system', 'user')), 
	CONSTRAINT ck_import_relationship_definitions_source_entity_present CHECK (length(btrim(source_entity)) > 0), 
	CONSTRAINT ck_import_relationship_definitions_source_field_present CHECK (length(btrim(source_field)) > 0), 
	CONSTRAINT ck_import_relationship_definitions_target_entity_present CHECK (length(btrim(target_entity)) > 0), 
	CONSTRAINT ck_import_relationship_definitions_target_field_present CHECK (length(btrim(target_field)) > 0), 
	CONSTRAINT ck_import_relationship_definitions_review_matches_status CHECK ((status = 'suggested') = review_required), 
	CONSTRAINT ck_import_relationship_definitions_trusted CHECK (status <> 'trusted' OR (origin = 'registry' AND confirmed_by = 'system' AND user_modified = false AND review_required = false)), 
	CONSTRAINT ck_import_relationship_definitions_human_decision CHECK (status NOT IN ('approved', 'rejected') OR confirmed_by = 'user'), 
	CONSTRAINT ck_import_relationship_definitions_suggested CHECK (status <> 'suggested' OR (confirmed_by IS NULL AND review_required = true)), 
	CONSTRAINT ck_import_relationship_definitions_direct_role CHECK (role <> 'direct' OR (parent_definition_id IS NULL AND prior_direct IS NULL AND junction_entity IS NULL AND cardinality IN ('one_to_one', 'many_to_one', 'one_to_many'))), 
	CONSTRAINT ck_import_relationship_definitions_many_to_many_role CHECK (role <> 'many_to_many' OR (cardinality = 'many_to_many' AND junction_entity IS NOT NULL AND length(btrim(junction_entity)) > 0 AND parent_definition_id IS NULL AND prior_direct IS NULL AND origin = 'user' AND status <> 'trusted' AND fk_entity IS NULL AND fk_field IS NULL AND referenced_entity IS NULL AND referenced_field IS NULL)), 
	CONSTRAINT ck_import_relationship_definitions_junction_fk_role CHECK (role <> 'junction_fk' OR (cardinality = 'many_to_one' AND parent_definition_id IS NOT NULL AND prior_direct IS NOT NULL AND junction_entity IS NULL AND status IN ('trusted', 'approved') AND fk_entity IS NOT NULL AND fk_field IS NOT NULL AND referenced_entity IS NOT NULL AND referenced_field IS NOT NULL)), 
	CONSTRAINT ck_import_relationship_definitions_fk_direction CHECK ((cardinality IN ('many_to_one', 'one_to_one') AND fk_entity = source_entity AND fk_field = source_field AND referenced_entity = target_entity AND referenced_field = target_field) OR (cardinality = 'one_to_many' AND fk_entity = target_entity AND fk_field = target_field AND referenced_entity = source_entity AND referenced_field = source_field) OR (cardinality = 'many_to_many' AND fk_entity IS NULL AND fk_field IS NULL AND referenced_entity IS NULL AND referenced_field IS NULL)), 
	CONSTRAINT fk_import_relationship_definitions_job_workspace_import_jobs FOREIGN KEY(job_id, workspace_id) REFERENCES import_jobs (id, workspace_id) ON DELETE CASCADE, 
	CONSTRAINT fk_import_relationship_definitions_detection_revision FOREIGN KEY(job_id, workspace_id, mapping_revision) REFERENCES import_relationship_detections (job_id, workspace_id, mapping_revision) ON DELETE CASCADE, 
	CONSTRAINT fk_import_relationship_definitions_parent_workspace FOREIGN KEY(parent_definition_id, workspace_id) REFERENCES import_relationship_definitions (id, workspace_id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED
)""",
    "CREATE UNIQUE INDEX uq_import_relationship_definitions_fk ON import_relationship_definitions (job_id, mapping_revision, fk_entity, fk_field, referenced_entity, referenced_field) WHERE fk_entity IS NOT NULL",
    "CREATE UNIQUE INDEX uq_import_relationship_definitions_nm_undirected ON import_relationship_definitions (job_id, mapping_revision, junction_entity, LEAST(source_entity, target_entity), (CASE WHEN source_entity < target_entity THEN source_field WHEN target_entity < source_entity THEN target_field ELSE LEAST(source_field, target_field) END), GREATEST(source_entity, target_entity), (CASE WHEN source_entity > target_entity THEN source_field WHEN target_entity > source_entity THEN target_field ELSE GREATEST(source_field, target_field) END)) WHERE role = 'many_to_many'",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP TABLE IF EXISTS import_relationship_definitions",
    "DROP TABLE IF EXISTS import_relationship_detections",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
