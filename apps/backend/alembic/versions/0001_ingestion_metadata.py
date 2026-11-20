"""Ingestion metadata tables.

Revision ID: 0001_ingestion_metadata
Revises:
Create Date: 2026-11-20

Frozen DDL for workspaces, jobs, column profiles, relationship candidates,
previews, issues, and provenance. Operational entity tables are not included.
Once this revision has been applied, add a new revision instead of editing it.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_ingestion_metadata"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    'CREATE TABLE schema_versions (\n\tid UUID NOT NULL, \n\tversion VARCHAR(32) NOT NULL, \n\tdocument JSONB NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_schema_versions PRIMARY KEY (id), \n\tCONSTRAINT ck_schema_versions_version_present CHECK (length(btrim(version)) > 0), \n\tCONSTRAINT uq_schema_versions_version UNIQUE (version)\n)',
    'CREATE TABLE workspaces (\n\tid UUID NOT NULL, \n\tname VARCHAR(200) NOT NULL, \n\tslug VARCHAR(80) NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_workspaces PRIMARY KEY (id), \n\tCONSTRAINT ck_workspaces_name_present CHECK (length(btrim(name)) > 0), \n\tCONSTRAINT ck_workspaces_slug_present CHECK (length(btrim(slug)) > 0), \n\tCONSTRAINT uq_workspaces_slug UNIQUE (slug)\n)',
    "CREATE TABLE mapping_profiles (\n\tid UUID NOT NULL, \n\tworkspace_id UUID NOT NULL, \n\tname VARCHAR(200) NOT NULL, \n\tversion INTEGER NOT NULL, \n\tstatus VARCHAR(32) NOT NULL, \n\tschema_version_id UUID NOT NULL, \n\tstructural_fingerprint VARCHAR(64) NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_mapping_profiles PRIMARY KEY (id), \n\tCONSTRAINT uq_mapping_profiles_workspace_name_version UNIQUE (workspace_id, name, version), \n\tCONSTRAINT ck_mapping_profiles_version_positive CHECK (version >= 1), \n\tCONSTRAINT ck_mapping_profiles_status CHECK (status IN ('draft', 'active')), \n\tCONSTRAINT ck_mapping_profiles_name_present CHECK (length(btrim(name)) > 0), \n\tCONSTRAINT ck_mapping_profiles_fingerprint_sha256 CHECK (structural_fingerprint ~ '^[0-9a-fA-F]{64}$'), \n\tCONSTRAINT fk_mapping_profiles_workspace_id_workspaces FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT, \n\tCONSTRAINT fk_mapping_profiles_schema_version_id_schema_versions FOREIGN KEY(schema_version_id) REFERENCES schema_versions (id) ON DELETE RESTRICT\n)",
    'CREATE INDEX ix_mapping_profiles_schema_version_id ON mapping_profiles (schema_version_id)',
    'CREATE INDEX ix_mapping_profiles_workspace_id ON mapping_profiles (workspace_id)',
    "CREATE TABLE field_mappings (\n\tid UUID NOT NULL, \n\tprofile_id UUID NOT NULL, \n\tsheet_name VARCHAR(255) NOT NULL, \n\tsource_field VARCHAR(255) NOT NULL, \n\tcanonical_entity VARCHAR(64), \n\tcanonical_field VARCHAR(64), \n\tdisposition VARCHAR(32) NOT NULL, \n\ttransform_spec VARCHAR(255), \n\trank_score FLOAT NOT NULL, \n\texplanation JSONB NOT NULL, \n\torigin VARCHAR(32) NOT NULL, \n\tCONSTRAINT pk_field_mappings PRIMARY KEY (id), \n\tCONSTRAINT uq_field_mappings_profile_sheet_source UNIQUE (profile_id, sheet_name, source_field), \n\tCONSTRAINT ck_field_mappings_source_field_present CHECK (length(btrim(source_field)) > 0), \n\tCONSTRAINT ck_field_mappings_rank_score_range CHECK (rank_score >= 0 AND rank_score <= 1), \n\tCONSTRAINT ck_field_mappings_disposition CHECK (disposition IN ('map', 'custom', 'ignore')), \n\tCONSTRAINT ck_field_mappings_origin CHECK (origin IN ('synonym', 'profile', 'llm', 'human')), \n\tCONSTRAINT ck_field_mappings_disposition_field CHECK ((disposition = 'map' AND canonical_entity IS NOT NULL AND canonical_field IS NOT NULL) OR (disposition IN ('custom', 'ignore') AND canonical_field IS NULL)), \n\tCONSTRAINT fk_field_mappings_profile_id_mapping_profiles FOREIGN KEY(profile_id) REFERENCES mapping_profiles (id) ON DELETE CASCADE\n)",
    'CREATE INDEX ix_field_mappings_profile_id ON field_mappings (profile_id)',
    "CREATE TABLE import_jobs (\n\tid UUID NOT NULL, \n\tworkspace_id UUID NOT NULL, \n\tstatus VARCHAR(32) NOT NULL, \n\tfilename VARCHAR(255) NOT NULL, \n\tsha256 VARCHAR(64) NOT NULL, \n\tmapping_profile_id UUID, \n\tmapping_revision INTEGER DEFAULT 0 NOT NULL, \n\tallow_partial BOOLEAN DEFAULT false NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_import_jobs PRIMARY KEY (id), \n\tCONSTRAINT ck_import_jobs_mapping_revision_nonnegative CHECK (mapping_revision >= 0), \n\tCONSTRAINT ck_import_jobs_status CHECK (status IN ('received', 'needs_review', 'confirmed', 'committing', 'committed', 'failed')), \n\tCONSTRAINT ck_import_jobs_sha256_hex CHECK (sha256 ~ '^[0-9a-fA-F]{64}$'), \n\tCONSTRAINT ck_import_jobs_filename_present CHECK (length(btrim(filename)) > 0), \n\tCONSTRAINT fk_import_jobs_workspace_id_workspaces FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT, \n\tCONSTRAINT fk_import_jobs_mapping_profile_id_mapping_profiles FOREIGN KEY(mapping_profile_id) REFERENCES mapping_profiles (id) ON DELETE SET NULL\n)",
    'CREATE INDEX ix_import_jobs_mapping_profile_id ON import_jobs (mapping_profile_id)',
    'CREATE INDEX ix_import_jobs_workspace_id ON import_jobs (workspace_id)',
    "CREATE UNIQUE INDEX uq_import_jobs_one_committing_per_workspace ON import_jobs (workspace_id) WHERE status = 'committing'",
    "CREATE TABLE import_issues (\n\tid UUID NOT NULL, \n\tjob_id UUID NOT NULL, \n\tseverity VARCHAR(32) NOT NULL, \n\tsheet_name VARCHAR(255), \n\tsource_row INTEGER, \n\tfield_name VARCHAR(255), \n\tcode VARCHAR(80) NOT NULL, \n\tmessage TEXT NOT NULL, \n\tCONSTRAINT pk_import_issues PRIMARY KEY (id), \n\tCONSTRAINT ck_import_issues_severity CHECK (severity IN ('error', 'warning')), \n\tCONSTRAINT fk_import_issues_job_id_import_jobs FOREIGN KEY(job_id) REFERENCES import_jobs (id) ON DELETE CASCADE\n)",
    'CREATE INDEX ix_import_issues_job_id ON import_issues (job_id)',
    'CREATE TABLE import_previews (\n\tid UUID NOT NULL, \n\tjob_id UUID NOT NULL, \n\tmapping_revision INTEGER NOT NULL, \n\tinsert_count INTEGER DEFAULT 0 NOT NULL, \n\tupdate_count INTEGER DEFAULT 0 NOT NULL, \n\tunchanged_count INTEGER DEFAULT 0 NOT NULL, \n\treject_count INTEGER DEFAULT 0 NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_import_previews PRIMARY KEY (id), \n\tCONSTRAINT ck_import_previews_mapping_revision_nonnegative CHECK (mapping_revision >= 0), \n\tCONSTRAINT ck_import_previews_counts_nonnegative CHECK (insert_count >= 0 AND update_count >= 0 AND unchanged_count >= 0 AND reject_count >= 0), \n\tCONSTRAINT fk_import_previews_job_id_import_jobs FOREIGN KEY(job_id) REFERENCES import_jobs (id) ON DELETE CASCADE\n)',
    'CREATE INDEX ix_import_previews_job_id ON import_previews (job_id)',
    "CREATE TABLE import_provenance (\n\tid UUID NOT NULL, \n\tjob_id UUID NOT NULL, \n\tentity_type VARCHAR(64) NOT NULL, \n\tcanonical_row_id UUID, \n\tsource_sheet VARCHAR(255) NOT NULL, \n\tsource_row INTEGER NOT NULL, \n\tsource_identifier VARCHAR(255) NOT NULL, \n\taction VARCHAR(32) NOT NULL, \n\tprevious_hash VARCHAR(64), \n\tnew_hash VARCHAR(64), \n\tCONSTRAINT pk_import_provenance PRIMARY KEY (id), \n\tCONSTRAINT ck_import_provenance_source_row_nonnegative CHECK (source_row >= 0), \n\tCONSTRAINT ck_import_provenance_action CHECK (action IN ('insert', 'update', 'unchanged')), \n\tCONSTRAINT ck_import_provenance_previous_hash_sha256 CHECK (previous_hash IS NULL OR previous_hash ~ '^[0-9a-fA-F]{64}$'), \n\tCONSTRAINT ck_import_provenance_new_hash_sha256 CHECK (new_hash IS NULL OR new_hash ~ '^[0-9a-fA-F]{64}$'), \n\tCONSTRAINT fk_import_provenance_job_id_import_jobs FOREIGN KEY(job_id) REFERENCES import_jobs (id) ON DELETE CASCADE\n)",
    "COMMENT ON COLUMN import_provenance.canonical_row_id IS 'Operational row id. No foreign key until entity tables exist.'",
    'CREATE INDEX ix_import_provenance_job_entity_identifier ON import_provenance (job_id, entity_type, source_identifier)',
    "CREATE TABLE uploaded_datasets (\n\tid UUID NOT NULL, \n\tjob_id UUID NOT NULL, \n\tstorage_key VARCHAR(500) NOT NULL, \n\tmedia_type VARCHAR(100) NOT NULL, \n\tsize BIGINT NOT NULL, \n\tchecksum VARCHAR(64) NOT NULL, \n\tCONSTRAINT pk_uploaded_datasets PRIMARY KEY (id), \n\tCONSTRAINT ck_uploaded_datasets_size_nonnegative CHECK (size >= 0), \n\tCONSTRAINT ck_uploaded_datasets_checksum_sha256 CHECK (checksum ~ '^[0-9a-fA-F]{64}$'), \n\tCONSTRAINT ck_uploaded_datasets_storage_key_present CHECK (length(btrim(storage_key)) > 0), \n\tCONSTRAINT uq_uploaded_datasets_job_id UNIQUE (job_id), \n\tCONSTRAINT fk_uploaded_datasets_job_id_import_jobs FOREIGN KEY(job_id) REFERENCES import_jobs (id) ON DELETE CASCADE\n)",
    'CREATE TABLE dataset_sheets (\n\tid UUID NOT NULL, \n\tdataset_id UUID NOT NULL, \n\tname VARCHAR(255) NOT NULL, \n\trow_count INTEGER NOT NULL, \n\tcolumn_count INTEGER NOT NULL, \n\theader_row INTEGER NOT NULL, \n\tclassified_entity VARCHAR(64), \n\tclassification_rank FLOAT NOT NULL, \n\tCONSTRAINT pk_dataset_sheets PRIMARY KEY (id), \n\tCONSTRAINT uq_dataset_sheets_dataset_name UNIQUE (dataset_id, name), \n\tCONSTRAINT ck_dataset_sheets_dimensions_nonnegative CHECK (row_count >= 0 AND column_count >= 0), \n\tCONSTRAINT ck_dataset_sheets_header_row_nonnegative CHECK (header_row >= 0), \n\tCONSTRAINT ck_dataset_sheets_classification_rank_nonnegative CHECK (classification_rank >= 0), \n\tCONSTRAINT fk_dataset_sheets_dataset_id_uploaded_datasets FOREIGN KEY(dataset_id) REFERENCES uploaded_datasets (id) ON DELETE CASCADE\n)',
    "COMMENT ON COLUMN dataset_sheets.header_row IS 'Zero-based index of the header row in the source file.'",
    'CREATE INDEX ix_dataset_sheets_dataset_id ON dataset_sheets (dataset_id)',
    "CREATE TABLE import_preview_rows (\n\tid UUID NOT NULL, \n\tpreview_id UUID NOT NULL, \n\tsheet_name VARCHAR(255) NOT NULL, \n\tsource_row INTEGER NOT NULL, \n\tentity_type VARCHAR(64), \n\tsource_identifier VARCHAR(255), \n\tproposed_action VARCHAR(32) NOT NULL, \n\trow_outcome VARCHAR(32) NOT NULL, \n\tfields JSONB NOT NULL, \n\tCONSTRAINT pk_import_preview_rows PRIMARY KEY (id), \n\tCONSTRAINT ck_import_preview_rows_source_row_nonnegative CHECK (source_row >= 0), \n\tCONSTRAINT ck_import_preview_rows_proposed_action CHECK (proposed_action IN ('insert', 'update', 'unchanged', 'reject')), \n\tCONSTRAINT ck_import_preview_rows_row_outcome CHECK (row_outcome IN ('valid', 'warning', 'error')), \n\tCONSTRAINT fk_import_preview_rows_preview_id_import_previews FOREIGN KEY(preview_id) REFERENCES import_previews (id) ON DELETE CASCADE\n)",
    'CREATE INDEX ix_import_preview_rows_preview_id ON import_preview_rows (preview_id)',
    "CREATE TABLE column_profiles (\n\tid UUID NOT NULL, \n\tsheet_id UUID NOT NULL, \n\tsource_name VARCHAR(255) NOT NULL, \n\tordinal INTEGER NOT NULL, \n\tinferred_type VARCHAR(32), \n\tnull_count INTEGER NOT NULL, \n\tnull_ratio FLOAT NOT NULL, \n\tdistinct_count INTEGER NOT NULL, \n\tdistinct_ratio FLOAT NOT NULL, \n\tmin_value TEXT, \n\tmax_value TEXT, \n\tdate_formats JSONB DEFAULT '{}'::jsonb NOT NULL, \n\tcurrencies JSONB DEFAULT '{}'::jsonb NOT NULL, \n\tsample_values JSONB DEFAULT '[]'::jsonb NOT NULL, \n\tpattern_tags JSONB DEFAULT '[]'::jsonb NOT NULL, \n\tCONSTRAINT pk_column_profiles PRIMARY KEY (id), \n\tCONSTRAINT uq_column_profiles_sheet_ordinal UNIQUE (sheet_id, ordinal), \n\tCONSTRAINT ck_column_profiles_ordinal_nonnegative CHECK (ordinal >= 0), \n\tCONSTRAINT ck_column_profiles_counts_nonnegative CHECK (null_count >= 0 AND distinct_count >= 0), \n\tCONSTRAINT ck_column_profiles_ratios_range CHECK (null_ratio >= 0 AND null_ratio <= 1 AND distinct_ratio >= 0 AND distinct_ratio <= 1), \n\tCONSTRAINT fk_column_profiles_sheet_id_dataset_sheets FOREIGN KEY(sheet_id) REFERENCES dataset_sheets (id) ON DELETE CASCADE\n)",
    'CREATE INDEX ix_column_profiles_sheet_id ON column_profiles (sheet_id)',
    "CREATE TABLE column_relationship_candidates (\n\tid UUID NOT NULL, \n\tleft_sheet_id UUID NOT NULL, \n\tright_sheet_id UUID NOT NULL, \n\tleft_column VARCHAR(255) NOT NULL, \n\tright_column VARCHAR(255) NOT NULL, \n\toverlap_count INTEGER NOT NULL, \n\tleft_coverage FLOAT NOT NULL, \n\tright_coverage FLOAT NOT NULL, \n\tkind VARCHAR(32) DEFAULT 'identifier_reference' NOT NULL, \n\tCONSTRAINT pk_column_relationship_candidates PRIMARY KEY (id), \n\tCONSTRAINT ck_column_relationship_candidates_overlap_nonnegative CHECK (overlap_count >= 0), \n\tCONSTRAINT ck_column_relationship_candidates_kind CHECK (kind IN ('identifier_reference')), \n\tCONSTRAINT ck_column_relationship_candidates_coverage_range CHECK (left_coverage >= 0 AND left_coverage <= 1 AND right_coverage >= 0 AND right_coverage <= 1), \n\tCONSTRAINT fk_column_relationship_candidates_left_sheet_id_dataset_sheets FOREIGN KEY(left_sheet_id) REFERENCES dataset_sheets (id) ON DELETE CASCADE, \n\tCONSTRAINT fk_column_relationship_candidates_right_sheet_id_dataset_sheets FOREIGN KEY(right_sheet_id) REFERENCES dataset_sheets (id) ON DELETE CASCADE\n)",
    "COMMENT ON TABLE column_relationship_candidates IS 'Identifier overlap hints. These rows are not foreign keys.'",
    'CREATE INDEX ix_column_relationship_candidates_left_sheet_id ON column_relationship_candidates (left_sheet_id)',
    'CREATE INDEX ix_column_relationship_candidates_right_sheet_id ON column_relationship_candidates (right_sheet_id)',
    "CREATE FUNCTION relay_reject_schema_version_mutation()\nRETURNS trigger\nLANGUAGE plpgsql\nAS $$\nBEGIN\n    RAISE EXCEPTION 'schema_versions rows are immutable';\nEND;\n$$",
    'CREATE TRIGGER schema_versions_immutable\nBEFORE UPDATE OR DELETE ON schema_versions\nFOR EACH ROW\nEXECUTE FUNCTION relay_reject_schema_version_mutation()',
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    'DROP TRIGGER IF EXISTS schema_versions_immutable ON schema_versions',
    'DROP TABLE IF EXISTS column_relationship_candidates',
    'DROP TABLE IF EXISTS column_profiles',
    'DROP TABLE IF EXISTS import_preview_rows',
    'DROP TABLE IF EXISTS dataset_sheets',
    'DROP TABLE IF EXISTS uploaded_datasets',
    'DROP TABLE IF EXISTS import_provenance',
    'DROP TABLE IF EXISTS import_previews',
    'DROP TABLE IF EXISTS import_issues',
    'DROP TABLE IF EXISTS import_jobs',
    'DROP TABLE IF EXISTS field_mappings',
    'DROP TABLE IF EXISTS mapping_profiles',
    'DROP TABLE IF EXISTS workspaces',
    'DROP TABLE IF EXISTS schema_versions',
    'DROP FUNCTION IF EXISTS relay_reject_schema_version_mutation()',
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
