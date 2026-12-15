"""Store workspace-scoped structured datasets apart from documents and legacy imports.

Revision ID: 0010_structured_datasets
Revises: 0009_embedding_spaces
Create Date: 2026-12-13

Records keep original cell text in JSONB. Column rows hold inferred types and
optional semantic roles. Downgrade removes only these tables.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_structured_datasets"
down_revision: str | Sequence[str] | None = "0009_embedding_spaces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE structured_datasets (
	id UUID NOT NULL, 
	workspace_id UUID NOT NULL, 
	name VARCHAR(255) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_structured_datasets PRIMARY KEY (id), 
	CONSTRAINT ck_structured_datasets_name_present CHECK (length(btrim(name)) > 0), 
	CONSTRAINT uq_structured_datasets_id_workspace UNIQUE (id, workspace_id), 
	CONSTRAINT fk_structured_datasets_workspace FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_structured_datasets_workspace_id ON structured_datasets (workspace_id)""",
    """CREATE TABLE structured_dataset_versions (
	id UUID NOT NULL, 
	dataset_id UUID NOT NULL, 
	workspace_id UUID NOT NULL, 
	version_number INTEGER NOT NULL, 
	previous_version_id UUID, 
	filename VARCHAR(255) NOT NULL, 
	file_type VARCHAR(8) NOT NULL, 
	content_type VARCHAR(128) NOT NULL, 
	file_size BIGINT NOT NULL, 
	checksum VARCHAR(64) NOT NULL, 
	storage_key VARCHAR(500) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	error_detail TEXT, 
	is_current BOOLEAN NOT NULL, 
	sheet_count INTEGER DEFAULT 0 NOT NULL, 
	row_count INTEGER DEFAULT 0 NOT NULL, 
	column_count INTEGER DEFAULT 0 NOT NULL, 
	error_count INTEGER DEFAULT 0 NOT NULL, 
	warning_count INTEGER DEFAULT 0 NOT NULL, 
	uploaded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_structured_dataset_versions PRIMARY KEY (id), 
	CONSTRAINT ck_structured_dataset_versions_status CHECK (status IN ('processing', 'profiling', 'validating', 'ready', 'failed')), 
	CONSTRAINT ck_structured_dataset_versions_file_type CHECK (file_type IN ('csv', 'xlsx')), 
	CONSTRAINT ck_structured_dataset_versions_file_size_nonnegative CHECK (file_size >= 0), 
	CONSTRAINT ck_structured_dataset_versions_checksum_sha256 CHECK (checksum ~ '^[0-9a-f]{64}$'), 
	CONSTRAINT ck_structured_dataset_versions_filename_present CHECK (length(btrim(filename)) > 0), 
	CONSTRAINT ck_structured_dataset_versions_content_type_present CHECK (length(btrim(content_type)) > 0), 
	CONSTRAINT ck_structured_dataset_versions_storage_key_present CHECK (length(btrim(storage_key)) > 0), 
	CONSTRAINT ck_structured_dataset_versions_version_number_positive CHECK (version_number >= 1), 
	CONSTRAINT ck_structured_dataset_versions_counts_nonnegative CHECK (sheet_count >= 0 AND row_count >= 0 AND column_count >= 0), 
	CONSTRAINT ck_structured_dataset_versions_issue_counts_nonnegative CHECK (error_count >= 0 AND warning_count >= 0), 
	CONSTRAINT uq_structured_dataset_versions_id_workspace UNIQUE (id, workspace_id), 
	CONSTRAINT uq_structured_dataset_versions_dataset_number UNIQUE (dataset_id, version_number), 
	CONSTRAINT fk_structured_dataset_versions_dataset FOREIGN KEY(dataset_id, workspace_id) REFERENCES structured_datasets (id, workspace_id) ON DELETE CASCADE, 
	CONSTRAINT fk_structured_dataset_versions_previous FOREIGN KEY(previous_version_id) REFERENCES structured_dataset_versions (id) ON DELETE SET NULL
)""",
    """CREATE INDEX ix_structured_dataset_versions_previous_version_id ON structured_dataset_versions (previous_version_id)""",
    """CREATE INDEX ix_structured_dataset_versions_workspace_id ON structured_dataset_versions (workspace_id)""",
    """CREATE UNIQUE INDEX uq_structured_dataset_versions_current ON structured_dataset_versions (dataset_id) WHERE is_current""",
    """CREATE TABLE structured_tables (
	id UUID NOT NULL, 
	version_id UUID NOT NULL, 
	workspace_id UUID NOT NULL, 
	position INTEGER NOT NULL, 
	name VARCHAR(255) NOT NULL, 
	row_count INTEGER DEFAULT 0 NOT NULL, 
	column_count INTEGER DEFAULT 0 NOT NULL, 
	blank_row_count INTEGER DEFAULT 0 NOT NULL, 
	is_empty BOOLEAN NOT NULL, 
	suggested_domain VARCHAR(64), 
	domain_confidence NUMERIC(4, 3), 
	CONSTRAINT pk_structured_tables PRIMARY KEY (id), 
	CONSTRAINT ck_structured_tables_name_present CHECK (length(btrim(name)) > 0), 
	CONSTRAINT ck_structured_tables_position_nonnegative CHECK (position >= 0), 
	CONSTRAINT ck_structured_tables_counts_nonnegative CHECK (row_count >= 0 AND column_count >= 0 AND blank_row_count >= 0), 
	CONSTRAINT ck_structured_tables_domain_confidence_range CHECK (domain_confidence IS NULL OR (domain_confidence >= 0 AND domain_confidence <= 1)), 
	CONSTRAINT uq_structured_tables_id_workspace UNIQUE (id, workspace_id), 
	CONSTRAINT uq_structured_tables_id_version UNIQUE (id, version_id), 
	CONSTRAINT uq_structured_tables_version_position UNIQUE (version_id, position), 
	CONSTRAINT uq_structured_tables_version_name UNIQUE (version_id, name), 
	CONSTRAINT fk_structured_tables_version FOREIGN KEY(version_id, workspace_id) REFERENCES structured_dataset_versions (id, workspace_id) ON DELETE CASCADE
)""",
    """CREATE TABLE structured_columns (
	id UUID NOT NULL, 
	table_id UUID NOT NULL, 
	workspace_id UUID NOT NULL, 
	ordinal INTEGER NOT NULL, 
	source_name TEXT NOT NULL, 
	inferred_type VARCHAR(32) NOT NULL, 
	semantic_role VARCHAR(64), 
	semantic_confidence NUMERIC(4, 3), 
	semantic_origin VARCHAR(32) NOT NULL, 
	validation_status VARCHAR(32) NOT NULL, 
	null_count INTEGER DEFAULT 0 NOT NULL, 
	distinct_count INTEGER DEFAULT 0 NOT NULL, 
	duplicate_count INTEGER DEFAULT 0 NOT NULL, 
	sample_values JSONB DEFAULT jsonb_build_array() NOT NULL, 
	min_value TEXT, 
	max_value TEXT, 
	candidates JSONB DEFAULT jsonb_build_array() NOT NULL, 
	CONSTRAINT pk_structured_columns PRIMARY KEY (id), 
	CONSTRAINT ck_structured_columns_ordinal_nonnegative CHECK (ordinal >= 0), 
	CONSTRAINT ck_structured_columns_source_name_present CHECK (length(btrim(source_name)) > 0), 
	CONSTRAINT ck_structured_columns_inferred_type CHECK (inferred_type IN ('string', 'integer', 'decimal', 'boolean', 'date', 'datetime', 'unknown')), 
	CONSTRAINT ck_structured_columns_semantic_origin CHECK (semantic_origin IN ('system', 'user', 'unresolved')), 
	CONSTRAINT ck_structured_columns_validation_status CHECK (validation_status IN ('inferred', 'confirmed', 'unresolved')), 
	CONSTRAINT ck_structured_columns_counts_nonnegative CHECK (null_count >= 0 AND distinct_count >= 0 AND duplicate_count >= 0), 
	CONSTRAINT ck_structured_columns_semantic_confidence_range CHECK (semantic_confidence IS NULL OR (semantic_confidence >= 0 AND semantic_confidence <= 1)), 
	CONSTRAINT ck_structured_columns_semantic_assignment CHECK ((semantic_origin = 'unresolved' AND validation_status = 'unresolved' AND semantic_role IS NULL) OR (semantic_origin = 'system' AND validation_status = 'inferred' AND semantic_role IS NOT NULL) OR (semantic_origin = 'user' AND validation_status = 'confirmed' AND semantic_role IS NOT NULL)), 
	CONSTRAINT uq_structured_columns_id_workspace UNIQUE (id, workspace_id), 
	CONSTRAINT uq_structured_columns_id_table UNIQUE (id, table_id), 
	CONSTRAINT uq_structured_columns_table_ordinal UNIQUE (table_id, ordinal), 
	CONSTRAINT fk_structured_columns_table FOREIGN KEY(table_id, workspace_id) REFERENCES structured_tables (id, workspace_id) ON DELETE CASCADE
)""",
    """CREATE TABLE structured_records (
	id UUID NOT NULL, 
	table_id UUID NOT NULL, 
	workspace_id UUID NOT NULL, 
	row_index INTEGER NOT NULL, 
	source_values JSONB DEFAULT jsonb_build_array() NOT NULL, 
	CONSTRAINT pk_structured_records PRIMARY KEY (id), 
	CONSTRAINT ck_structured_records_row_index_nonnegative CHECK (row_index >= 0), 
	CONSTRAINT uq_structured_records_table_row UNIQUE (table_id, row_index), 
	CONSTRAINT fk_structured_records_table FOREIGN KEY(table_id, workspace_id) REFERENCES structured_tables (id, workspace_id) ON DELETE CASCADE
)""",
    """CREATE TABLE structured_issues (
	id UUID NOT NULL, 
	version_id UUID NOT NULL, 
	workspace_id UUID NOT NULL, 
	table_id UUID, 
	column_id UUID, 
	row_index INTEGER, 
	severity VARCHAR(32) NOT NULL, 
	code VARCHAR(64) NOT NULL, 
	message TEXT NOT NULL, 
	source_value TEXT, 
	CONSTRAINT pk_structured_issues PRIMARY KEY (id), 
	CONSTRAINT ck_structured_issues_severity CHECK (severity IN ('error', 'warning')), 
	CONSTRAINT ck_structured_issues_code_present CHECK (length(btrim(code)) > 0), 
	CONSTRAINT ck_structured_issues_message_present CHECK (length(btrim(message)) > 0), 
	CONSTRAINT ck_structured_issues_row_index_nonnegative CHECK (row_index IS NULL OR row_index >= 0), 
	CONSTRAINT ck_structured_issues_column_requires_table CHECK (column_id IS NULL OR table_id IS NOT NULL), 
	CONSTRAINT uq_structured_issues_id_workspace UNIQUE (id, workspace_id), 
	CONSTRAINT fk_structured_issues_version FOREIGN KEY(version_id, workspace_id) REFERENCES structured_dataset_versions (id, workspace_id) ON DELETE CASCADE, 
	CONSTRAINT fk_structured_issues_table FOREIGN KEY(table_id, version_id) REFERENCES structured_tables (id, version_id) ON DELETE CASCADE, 
	CONSTRAINT fk_structured_issues_column FOREIGN KEY(column_id, table_id) REFERENCES structured_columns (id, table_id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_structured_issues_column_id ON structured_issues (column_id)""",
    """CREATE INDEX ix_structured_issues_table_id ON structured_issues (table_id)""",
    """CREATE INDEX ix_structured_issues_version_id ON structured_issues (version_id)""",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP TABLE IF EXISTS structured_issues",
    "DROP TABLE IF EXISTS structured_records",
    "DROP TABLE IF EXISTS structured_columns",
    "DROP TABLE IF EXISTS structured_tables",
    "DROP TABLE IF EXISTS structured_dataset_versions",
    "DROP TABLE IF EXISTS structured_datasets",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
