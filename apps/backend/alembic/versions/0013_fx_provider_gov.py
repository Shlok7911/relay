"""FX ingestion history and workspace provider preference.

Revision ID: 0013_fx_provider_gov
Revises: 0012_fx_reporting
Create Date: 2026-12-14

Additive tables only. Existing exchange rates and source datasets are untouched.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013_fx_provider_gov"
down_revision: str | Sequence[str] | None = "0012_fx_reporting"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE fx_ingestion_runs (
	id UUID NOT NULL,
	provider VARCHAR(64) NOT NULL,
	started_at TIMESTAMP WITH TIME ZONE NOT NULL,
	finished_at TIMESTAMP WITH TIME ZONE,
	status VARCHAR(16) NOT NULL,
	requested_pairs INTEGER DEFAULT 0 NOT NULL,
	fetched_pairs INTEGER DEFAULT 0 NOT NULL,
	missing_pairs VARCHAR(512) DEFAULT '' NOT NULL,
	failed_requests INTEGER DEFAULT 0 NOT NULL,
	observation_start DATE,
	observation_end DATE,
	error_summary VARCHAR(2000) DEFAULT '' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_fx_ingestion_runs PRIMARY KEY (id),
	CONSTRAINT ck_fx_ingestion_runs_provider_present CHECK (length(btrim(provider)) > 0),
	CONSTRAINT ck_fx_ingestion_runs_status_known CHECK (status in ('succeeded', 'partial', 'failed')),
	CONSTRAINT ck_fx_ingestion_runs_requested_pairs_nonnegative CHECK (requested_pairs >= 0),
	CONSTRAINT ck_fx_ingestion_runs_fetched_pairs_nonnegative CHECK (fetched_pairs >= 0),
	CONSTRAINT ck_fx_ingestion_runs_failed_requests_nonnegative CHECK (failed_requests >= 0)
)""",
    """CREATE INDEX ix_fx_ingestion_runs_provider_started ON fx_ingestion_runs (provider, started_at)""",
    """CREATE TABLE workspace_fx_policies (
	workspace_id UUID NOT NULL,
	preferred_provider VARCHAR(64) DEFAULT 'frankfurter' NOT NULL,
	allow_fallback BOOLEAN DEFAULT false NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_workspace_fx_policies PRIMARY KEY (workspace_id),
	CONSTRAINT ck_workspace_fx_policies_preferred_provider_known CHECK (preferred_provider in ('frankfurter', 'qcb')),
	CONSTRAINT fk_workspace_fx_policies_workspace FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE
)""",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP TABLE IF EXISTS workspace_fx_policies",
    "DROP TABLE IF EXISTS fx_ingestion_runs",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
