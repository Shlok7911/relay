"""Append-only mapping assist runs and validated suggestions.

Revision ID: 0006_mapping_assist
Revises: 0005_operational_import
Create Date: 2026-12-03

Assist history is not a live dependency of mapping profiles. Upgrade does not
backfill existing jobs. Downgrade drops only these objects.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006_mapping_assist"
down_revision: str | Sequence[str] | None = "0005_operational_import"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    "CREATE TABLE mapping_assist_runs (\n\tid UUID NOT NULL, \n\tworkspace_id UUID NOT NULL, \n\tjob_id UUID NOT NULL, \n\tattempt_number INTEGER NOT NULL, \n\tcontext_document JSONB NOT NULL, \n\tcontext_sha256 VARCHAR(64) NOT NULL, \n\tschema_version VARCHAR(32) NOT NULL, \n\tstructural_fingerprint VARCHAR(64) NOT NULL, \n\tsaved_profile_id UUID, \n\tsaved_profile_version INTEGER, \n\tprovider VARCHAR(32) NOT NULL, \n\tmodel VARCHAR(128) NOT NULL, \n\tprompt_version VARCHAR(32) NOT NULL, \n\tstatus VARCHAR(16) NOT NULL, \n\tfailure_code VARCHAR(64), \n\teligible_count INTEGER NOT NULL, \n\tsuggestion_count INTEGER NOT NULL, \n\tdropped_count INTEGER NOT NULL, \n\topenai_completion_id VARCHAR(128), \n\topenai_response_model VARCHAR(128), \n\topenai_system_fingerprint VARCHAR(128), \n\tservice_tier VARCHAR(32), \n\tfinish_reason VARCHAR(32), \n\tprompt_tokens INTEGER, \n\tcompletion_tokens INTEGER, \n\ttotal_tokens INTEGER, \n\tcompletion_sha256 VARCHAR(64), \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_mapping_assist_runs PRIMARY KEY (id), \n\tCONSTRAINT uq_mapping_assist_runs_id_workspace UNIQUE (id, workspace_id), \n\tCONSTRAINT uq_mapping_assist_runs_id_job_workspace UNIQUE (id, job_id, workspace_id), \n\tCONSTRAINT uq_mapping_assist_runs_job_attempt UNIQUE (job_id, attempt_number), \n\tCONSTRAINT fk_mapping_assist_runs_workspace FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT, \n\tCONSTRAINT fk_mapping_assist_runs_job_workspace FOREIGN KEY(job_id, workspace_id) REFERENCES import_jobs (id, workspace_id) ON DELETE CASCADE, \n\tCONSTRAINT ck_mapping_assist_runs_attempt_positive CHECK (attempt_number >= 1), \n\tCONSTRAINT ck_mapping_assist_runs_context_sha256 CHECK (context_sha256 ~ '^[0-9a-fA-F]{64}$'), \n\tCONSTRAINT ck_mapping_assist_runs_structural_fingerprint CHECK (structural_fingerprint ~ '^[0-9a-fA-F]{64}$'), \n\tCONSTRAINT ck_mapping_assist_runs_schema_version_present CHECK (length(btrim(schema_version)) > 0), \n\tCONSTRAINT ck_mapping_assist_runs_saved_profile_pair CHECK ((saved_profile_id IS NULL AND saved_profile_version IS NULL) OR (saved_profile_id IS NOT NULL AND saved_profile_version IS NOT NULL AND saved_profile_version >= 1)), \n\tCONSTRAINT ck_mapping_assist_runs_provider_present CHECK (length(btrim(provider)) > 0), \n\tCONSTRAINT ck_mapping_assist_runs_prompt_version_present CHECK (length(btrim(prompt_version)) > 0), \n\tCONSTRAINT ck_mapping_assist_runs_status CHECK (status IN ('completed', 'fallback')), \n\tCONSTRAINT ck_mapping_assist_runs_failure_code CHECK ((status = 'completed' AND failure_code IS NULL) OR (status = 'fallback' AND failure_code IS NOT NULL AND length(btrim(failure_code)) > 0)), \n\tCONSTRAINT ck_mapping_assist_runs_counts_nonnegative CHECK (eligible_count >= 0 AND suggestion_count >= 0 AND dropped_count >= 0), \n\tCONSTRAINT ck_mapping_assist_runs_tokens_nonnegative CHECK ((prompt_tokens IS NULL OR prompt_tokens >= 0) AND (completion_tokens IS NULL OR completion_tokens >= 0) AND (total_tokens IS NULL OR total_tokens >= 0)), \n\tCONSTRAINT ck_mapping_assist_runs_completion_sha256 CHECK (completion_sha256 IS NULL OR completion_sha256 ~ '^[0-9a-fA-F]{64}$')\n)",
    'CREATE INDEX ix_mapping_assist_runs_job_id ON mapping_assist_runs (job_id)',
    'CREATE INDEX ix_mapping_assist_runs_workspace_id ON mapping_assist_runs (workspace_id)',
    "CREATE TABLE mapping_assist_suggestions (\n\tid UUID NOT NULL, \n\trun_id UUID NOT NULL, \n\tjob_id UUID NOT NULL, \n\tworkspace_id UUID NOT NULL, \n\tsheet_name VARCHAR(255) NOT NULL, \n\tsource_field VARCHAR(255) NOT NULL, \n\tcanonical_entity VARCHAR(64) NOT NULL, \n\tcanonical_field VARCHAR(64) NOT NULL, \n\tsuggestion_kind VARCHAR(16) NOT NULL, \n\tdisposition VARCHAR(16) NOT NULL, \n\trelay_rank FLOAT NOT NULL, \n\tmodel_confidence FLOAT NOT NULL, \n\treview_required BOOLEAN NOT NULL, \n\ttype_fit VARCHAR(16) NOT NULL, \n\texplanation JSONB NOT NULL, \n\talternatives JSONB NOT NULL, \n\tconflicts_with JSONB, \n\tcolumn_context_sha256 VARCHAR(64) NOT NULL, \n\tCONSTRAINT pk_mapping_assist_suggestions PRIMARY KEY (id), \n\tCONSTRAINT fk_mapping_assist_suggestions_run_ownership FOREIGN KEY(run_id, job_id, workspace_id) REFERENCES mapping_assist_runs (id, job_id, workspace_id) ON DELETE CASCADE, \n\tCONSTRAINT uq_mapping_assist_suggestions_run_column UNIQUE (run_id, sheet_name, source_field), \n\tCONSTRAINT ck_mapping_assist_suggestions_sheet_present CHECK (length(btrim(sheet_name)) > 0), \n\tCONSTRAINT ck_mapping_assist_suggestions_source_present CHECK (length(btrim(source_field)) > 0), \n\tCONSTRAINT ck_mapping_assist_suggestions_entity_present CHECK (length(btrim(canonical_entity)) > 0), \n\tCONSTRAINT ck_mapping_assist_suggestions_field_present CHECK (length(btrim(canonical_field)) > 0), \n\tCONSTRAINT ck_mapping_assist_suggestions_kind CHECK (suggestion_kind IN ('map', 'review')), \n\tCONSTRAINT ck_mapping_assist_suggestions_disposition CHECK (disposition IN ('map', 'custom')), \n\tCONSTRAINT ck_mapping_assist_suggestions_relay_rank CHECK (relay_rank >= 0 AND relay_rank <= 1), \n\tCONSTRAINT ck_mapping_assist_suggestions_model_confidence CHECK (model_confidence >= 0 AND model_confidence <= 1), \n\tCONSTRAINT ck_mapping_assist_suggestions_review_required CHECK (review_required IS TRUE), \n\tCONSTRAINT ck_mapping_assist_suggestions_type_fit CHECK (type_fit IN ('unknown', 'compatible', 'conflict')), \n\tCONSTRAINT ck_mapping_assist_suggestions_context_sha256 CHECK (column_context_sha256 ~ '^[0-9a-fA-F]{64}$')\n)",
    "CREATE FUNCTION relay_reject_mapping_assist_mutation()\nRETURNS trigger\nLANGUAGE plpgsql\nAS $$\nBEGIN\n    IF TG_OP = 'UPDATE' THEN\n        RAISE EXCEPTION 'mapping assist rows are append-only';\n    END IF;\n    IF TG_OP = 'DELETE' AND pg_trigger_depth() = 1 THEN\n        RAISE EXCEPTION 'mapping assist rows cannot be deleted directly';\n    END IF;\n    IF TG_OP = 'DELETE' THEN\n        RETURN OLD;\n    END IF;\n    RETURN NEW;\nEND;\n$$",
    'CREATE TRIGGER mapping_assist_runs_append_only\nBEFORE UPDATE OR DELETE ON mapping_assist_runs\nFOR EACH ROW\nEXECUTE FUNCTION relay_reject_mapping_assist_mutation()',
    'CREATE TRIGGER mapping_assist_suggestions_append_only\nBEFORE UPDATE OR DELETE ON mapping_assist_suggestions\nFOR EACH ROW\nEXECUTE FUNCTION relay_reject_mapping_assist_mutation()',
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    'DROP TRIGGER IF EXISTS mapping_assist_suggestions_append_only ON mapping_assist_suggestions',
    'DROP TRIGGER IF EXISTS mapping_assist_runs_append_only ON mapping_assist_runs',
    'DROP TABLE IF EXISTS mapping_assist_suggestions',
    'DROP TABLE IF EXISTS mapping_assist_runs',
    'DROP FUNCTION IF EXISTS relay_reject_mapping_assist_mutation()',
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
