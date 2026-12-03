"""Workspace profile and same-dataset candidate constraints.

Revision ID: 0002_isolation_constraints
Revises: 0001_ingestion_metadata
Create Date: 2026-12-02

``0001`` is already applied on the local Compose database, so these
constraints are a new revision. Existing candidates receive ``dataset_id``
from their left sheet before the foreign keys are added.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_isolation_constraints"
down_revision: str | Sequence[str] | None = "0001_ingestion_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE mapping_profiles ADD CONSTRAINT uq_mapping_profiles_id_workspace UNIQUE (id, workspace_id)",
    "ALTER TABLE import_jobs ADD CONSTRAINT fk_import_jobs_profile_workspace_mapping_profiles FOREIGN KEY (mapping_profile_id, workspace_id) REFERENCES mapping_profiles (id, workspace_id)",
    "ALTER TABLE dataset_sheets ADD CONSTRAINT uq_dataset_sheets_id_dataset UNIQUE (id, dataset_id)",
    "ALTER TABLE column_relationship_candidates ADD COLUMN dataset_id UUID",
    "UPDATE column_relationship_candidates AS candidate SET dataset_id = sheet.dataset_id FROM dataset_sheets AS sheet WHERE sheet.id = candidate.left_sheet_id",
    "ALTER TABLE column_relationship_candidates ALTER COLUMN dataset_id SET NOT NULL",
    "CREATE INDEX ix_column_relationship_candidates_dataset_id ON column_relationship_candidates (dataset_id)",
    "ALTER TABLE column_relationship_candidates DROP CONSTRAINT fk_column_relationship_candidates_left_sheet_id_dataset_sheets",
    "ALTER TABLE column_relationship_candidates DROP CONSTRAINT fk_column_relationship_candidates_right_sheet_id_dataset_sheets",
    "ALTER TABLE column_relationship_candidates ADD CONSTRAINT fk_column_relationship_candidates_left_sheet_dataset FOREIGN KEY (left_sheet_id, dataset_id) REFERENCES dataset_sheets (id, dataset_id) ON DELETE CASCADE",
    "ALTER TABLE column_relationship_candidates ADD CONSTRAINT fk_column_relationship_candidates_right_sheet_dataset FOREIGN KEY (right_sheet_id, dataset_id) REFERENCES dataset_sheets (id, dataset_id) ON DELETE CASCADE",
    "ALTER TABLE column_relationship_candidates ADD CONSTRAINT uq_column_relationship_candidates_columns UNIQUE (left_sheet_id, left_column, right_sheet_id, right_column)",
    "CREATE INDEX ix_import_preview_rows_preview_sheet_row ON import_preview_rows (preview_id, sheet_name, source_row)",
    "CREATE INDEX ix_import_issues_job_severity ON import_issues (job_id, severity)",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP INDEX IF EXISTS ix_import_issues_job_severity",
    "DROP INDEX IF EXISTS ix_import_preview_rows_preview_sheet_row",
    "ALTER TABLE column_relationship_candidates DROP CONSTRAINT IF EXISTS uq_column_relationship_candidates_columns",
    "ALTER TABLE column_relationship_candidates DROP CONSTRAINT IF EXISTS fk_column_relationship_candidates_right_sheet_dataset",
    "ALTER TABLE column_relationship_candidates DROP CONSTRAINT IF EXISTS fk_column_relationship_candidates_left_sheet_dataset",
    "DROP INDEX IF EXISTS ix_column_relationship_candidates_dataset_id",
    "ALTER TABLE column_relationship_candidates DROP COLUMN IF EXISTS dataset_id",
    "ALTER TABLE column_relationship_candidates ADD CONSTRAINT fk_column_relationship_candidates_left_sheet_id_dataset_sheets FOREIGN KEY (left_sheet_id) REFERENCES dataset_sheets (id) ON DELETE CASCADE",
    "ALTER TABLE column_relationship_candidates ADD CONSTRAINT fk_column_relationship_candidates_right_sheet_id_dataset_sheets FOREIGN KEY (right_sheet_id) REFERENCES dataset_sheets (id) ON DELETE CASCADE",
    "ALTER TABLE dataset_sheets DROP CONSTRAINT IF EXISTS uq_dataset_sheets_id_dataset",
    "ALTER TABLE import_jobs DROP CONSTRAINT IF EXISTS fk_import_jobs_profile_workspace_mapping_profiles",
    "ALTER TABLE mapping_profiles DROP CONSTRAINT IF EXISTS uq_mapping_profiles_id_workspace",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
