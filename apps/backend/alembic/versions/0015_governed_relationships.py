"""Workspace-scoped governed relationships for cross-dataset queries.

Revision ID: 0015_governed_relationships
Revises: 0014_fx_valuation
Create Date: 2026-12-14

Additive. Existing datasets, records, embeddings, and FX rows are untouched.
Discovered relationships are not inserted by this migration and are not approved.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015_governed_relationships"
down_revision: str | Sequence[str] | None = "0014_fx_valuation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE governed_relationships (
	id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	source_dataset_id UUID NOT NULL,
	source_version_id UUID NOT NULL,
	source_table_id UUID NOT NULL,
	source_column_id UUID NOT NULL,
	target_dataset_id UUID NOT NULL,
	target_version_id UUID NOT NULL,
	target_table_id UUID NOT NULL,
	target_column_id UUID NOT NULL,
	relationship_type VARCHAR(32) NOT NULL,
	cardinality VARCHAR(32) NOT NULL,
	discovery_method VARCHAR(32) NOT NULL,
	confidence NUMERIC(5, 4) NOT NULL,
	validation_status VARCHAR(32) NOT NULL,
	approval_status VARCHAR(32) DEFAULT 'pending' NOT NULL,
	fan_out_risk VARCHAR(16) NOT NULL,
	safe_for_execution BOOLEAN DEFAULT false NOT NULL,
	explanation TEXT,
	provenance JSONB DEFAULT '{}'::jsonb NOT NULL,
	evidence JSONB DEFAULT '{}'::jsonb NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_governed_relationships PRIMARY KEY (id),
	CONSTRAINT ck_governed_relationships_relationship_type CHECK (relationship_type IN ('primary_to_foreign', 'business_key', 'composite_key', 'derived')),
	CONSTRAINT ck_governed_relationships_cardinality CHECK (cardinality IN ('one_to_one', 'one_to_many', 'many_to_one', 'many_to_many')),
	CONSTRAINT ck_governed_relationships_discovery_method CHECK (discovery_method IN ('semantic_role', 'column_alias', 'value_overlap', 'manual')),
	CONSTRAINT ck_governed_relationships_validation_status CHECK (validation_status IN ('high_confidence_candidate', 'needs_review', 'rejected', 'approved', 'stale')),
	CONSTRAINT ck_governed_relationships_approval_status CHECK (approval_status IN ('pending', 'approved', 'rejected')),
	CONSTRAINT ck_governed_relationships_fan_out_risk CHECK (fan_out_risk IN ('none', 'controlled', 'unsafe')),
	CONSTRAINT ck_governed_relationships_confidence_range CHECK (confidence >= 0 AND confidence <= 1),
	CONSTRAINT ck_governed_relationships_execution_requires_approval CHECK (safe_for_execution = false OR (approval_status = 'approved' AND validation_status = 'approved' AND cardinality IN ('one_to_one', 'many_to_one') AND fan_out_risk <> 'unsafe')),
	CONSTRAINT uq_governed_relationships_version_columns UNIQUE (workspace_id, source_version_id, source_column_id, target_version_id, target_column_id),
	CONSTRAINT fk_governed_relationships_workspace FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
	CONSTRAINT fk_governed_relationships_source_dataset FOREIGN KEY(source_dataset_id, workspace_id) REFERENCES structured_datasets (id, workspace_id) ON DELETE CASCADE,
	CONSTRAINT fk_governed_relationships_target_dataset FOREIGN KEY(target_dataset_id, workspace_id) REFERENCES structured_datasets (id, workspace_id) ON DELETE CASCADE,
	CONSTRAINT fk_governed_relationships_source_version FOREIGN KEY(source_version_id, workspace_id) REFERENCES structured_dataset_versions (id, workspace_id) ON DELETE CASCADE,
	CONSTRAINT fk_governed_relationships_target_version FOREIGN KEY(target_version_id, workspace_id) REFERENCES structured_dataset_versions (id, workspace_id) ON DELETE CASCADE,
	CONSTRAINT fk_governed_relationships_source_table FOREIGN KEY(source_table_id, source_version_id) REFERENCES structured_tables (id, version_id) ON DELETE CASCADE,
	CONSTRAINT fk_governed_relationships_target_table FOREIGN KEY(target_table_id, target_version_id) REFERENCES structured_tables (id, version_id) ON DELETE CASCADE,
	CONSTRAINT fk_governed_relationships_source_column FOREIGN KEY(source_column_id, source_table_id) REFERENCES structured_columns (id, table_id) ON DELETE CASCADE,
	CONSTRAINT fk_governed_relationships_target_column FOREIGN KEY(target_column_id, target_table_id) REFERENCES structured_columns (id, table_id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_governed_relationships_workspace_id ON governed_relationships (workspace_id)""",
    """CREATE INDEX ix_governed_relationships_workspace_status ON governed_relationships (workspace_id, approval_status, validation_status)""",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP TABLE IF EXISTS governed_relationships",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
