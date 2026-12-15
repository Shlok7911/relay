"""Workspace data governance: headcount source, correction audit, currency metadata.

Revision ID: 0011_workspace_governance
Revises: 0010_structured_datasets
Create Date: 2026-12-14

All three tables are workspace-scoped and additive. Downgrade removes only
these tables; no existing dataset, version, or record rows are touched.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011_workspace_governance"
down_revision: str | Sequence[str] | None = "0010_structured_datasets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE workspace_headcount_configs (
	workspace_id UUID NOT NULL,
	headcount_dataset_id UUID,
	dataset_name_snapshot VARCHAR(255),
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_workspace_headcount_configs PRIMARY KEY (workspace_id),
	CONSTRAINT fk_workspace_headcount_configs_workspace FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
	CONSTRAINT fk_workspace_headcount_configs_dataset FOREIGN KEY(headcount_dataset_id, workspace_id) REFERENCES structured_datasets (id, workspace_id) ON DELETE SET NULL (headcount_dataset_id)
)""",
    """CREATE TABLE structured_column_corrections (
	id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	dataset_id UUID NOT NULL,
	version_id UUID NOT NULL,
	table_id UUID NOT NULL,
	column_id UUID NOT NULL,
	source_name TEXT NOT NULL,
	original_role VARCHAR(64),
	corrected_role VARCHAR(64),
	original_origin VARCHAR(32),
	reason TEXT NOT NULL,
	provenance VARCHAR(64) DEFAULT 'user_correction' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_structured_column_corrections PRIMARY KEY (id),
	CONSTRAINT ck_structured_column_corrections_source_name_present CHECK (length(btrim(source_name)) > 0),
	CONSTRAINT ck_structured_column_corrections_reason_present CHECK (length(btrim(reason)) > 0),
	CONSTRAINT fk_column_corrections_dataset FOREIGN KEY(dataset_id, workspace_id) REFERENCES structured_datasets (id, workspace_id) ON DELETE CASCADE,
	CONSTRAINT fk_column_corrections_version FOREIGN KEY(version_id, workspace_id) REFERENCES structured_dataset_versions (id, workspace_id) ON DELETE CASCADE,
	CONSTRAINT fk_column_corrections_column FOREIGN KEY(column_id, table_id) REFERENCES structured_columns (id, table_id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_column_corrections_column_id ON structured_column_corrections (column_id)""",
    """CREATE TABLE dataset_currency_metadata (
	id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	dataset_id UUID NOT NULL,
	version_id UUID NOT NULL,
	currency_code VARCHAR(3) NOT NULL,
	provenance_type VARCHAR(32) NOT NULL,
	source_reference TEXT NOT NULL,
	supplied_by VARCHAR(128) DEFAULT 'workspace_admin' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_dataset_currency_metadata PRIMARY KEY (id),
	CONSTRAINT ck_dataset_currency_metadata_currency_code_iso CHECK (currency_code ~ '^[A-Z]{3}$'),
	CONSTRAINT ck_dataset_currency_metadata_provenance_type CHECK (provenance_type IN ('source_column', 'manual_admin', 'integration')),
	CONSTRAINT ck_dataset_currency_metadata_source_reference_present CHECK (length(btrim(source_reference)) > 0),
	CONSTRAINT uq_dataset_currency_metadata_version UNIQUE (version_id),
	CONSTRAINT fk_currency_metadata_dataset FOREIGN KEY(dataset_id, workspace_id) REFERENCES structured_datasets (id, workspace_id) ON DELETE CASCADE,
	CONSTRAINT fk_currency_metadata_version FOREIGN KEY(version_id, workspace_id) REFERENCES structured_dataset_versions (id, workspace_id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_currency_metadata_dataset_id ON dataset_currency_metadata (dataset_id)""",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP TABLE IF EXISTS dataset_currency_metadata",
    "DROP TABLE IF EXISTS structured_column_corrections",
    "DROP TABLE IF EXISTS workspace_headcount_configs",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
