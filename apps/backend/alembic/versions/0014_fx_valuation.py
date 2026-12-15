"""FX rate meanings and workspace valuation policy.

Revision ID: 0014_fx_valuation
Revises: 0013_fx_provider_gov
Create Date: 2026-12-14

Additive columns and checks. Existing Frankfurter rows stay reference rates.
Existing Qatar Central Bank rows stay official buy rates. No source dataset
is rewritten.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014_fx_valuation"
down_revision: str | Sequence[str] | None = "0013_fx_provider_gov"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RATE_TYPES = (
    "'reference', 'official_buy', 'official_sell', 'indicative', "
    "'settlement', 'accounting_approved', 'official_buy_cross', 'identity'"
)

UPGRADE_STATEMENTS: tuple[str, ...] = (
    """ALTER TABLE workspace_fx_policies
	ADD COLUMN default_valuation_purpose VARCHAR(32) DEFAULT 'management_reporting' NOT NULL,
	ADD COLUMN allowed_rate_types VARCHAR(256) DEFAULT 'reference,official_buy,official_buy_cross' NOT NULL,
	ADD COLUMN allow_triangulation BOOLEAN DEFAULT false NOT NULL,
	ADD COLUMN allow_indicative BOOLEAN DEFAULT true NOT NULL,
	ADD COLUMN accounting_configured BOOLEAN DEFAULT false NOT NULL,
	ADD COLUMN settlement_configured BOOLEAN DEFAULT false NOT NULL""",
    """DO $$
BEGIN
	IF NOT EXISTS (
		SELECT 1 FROM pg_constraint
		WHERE conname = 'ck_workspace_fx_policies_valuation_purpose_known'
		AND conrelid = 'workspace_fx_policies'::regclass
	) THEN
		ALTER TABLE workspace_fx_policies
		ADD CONSTRAINT ck_workspace_fx_policies_valuation_purpose_known
		CHECK (default_valuation_purpose in ('informational', 'management_reporting', 'financial_reporting', 'accounting', 'settlement'));
	END IF;
END $$""",
    """DO $$
BEGIN
	IF NOT EXISTS (
		SELECT 1 FROM pg_constraint
		WHERE conname = 'ck_workspace_fx_policies_allowed_rate_types_present'
		AND conrelid = 'workspace_fx_policies'::regclass
	) THEN
		ALTER TABLE workspace_fx_policies
		ADD CONSTRAINT ck_workspace_fx_policies_allowed_rate_types_present
		CHECK (length(btrim(allowed_rate_types)) > 0);
	END IF;
END $$""",
    """DO $$
BEGIN
	IF NOT EXISTS (
		SELECT 1 FROM pg_constraint
		WHERE conname = 'ck_workspace_fx_policies_accounting_rate_type_required'
		AND conrelid = 'workspace_fx_policies'::regclass
	) THEN
		ALTER TABLE workspace_fx_policies
		ADD CONSTRAINT ck_workspace_fx_policies_accounting_rate_type_required
		CHECK (accounting_configured = false OR position('accounting_approved' in allowed_rate_types) > 0);
	END IF;
END $$""",
    """DO $$
BEGIN
	IF NOT EXISTS (
		SELECT 1 FROM pg_constraint
		WHERE conname = 'ck_workspace_fx_policies_settlement_rate_type_required'
		AND conrelid = 'workspace_fx_policies'::regclass
	) THEN
		ALTER TABLE workspace_fx_policies
		ADD CONSTRAINT ck_workspace_fx_policies_settlement_rate_type_required
		CHECK (settlement_configured = false OR position('settlement' in allowed_rate_types) > 0);
	END IF;
END $$""",
    f"""DO $$
BEGIN
	IF NOT EXISTS (
		SELECT 1 FROM pg_constraint
		WHERE conname = 'ck_exchange_rates_rate_type_known'
		AND conrelid = 'exchange_rates'::regclass
	) THEN
		ALTER TABLE exchange_rates
		ADD CONSTRAINT ck_exchange_rates_rate_type_known
		CHECK (rate_type in ({_RATE_TYPES}));
	END IF;
END $$""",
    f"""DO $$
BEGIN
	IF NOT EXISTS (
		SELECT 1 FROM pg_constraint
		WHERE conname = 'ck_exchange_rate_revisions_rate_type_known'
		AND conrelid = 'exchange_rate_revisions'::regclass
	) THEN
		ALTER TABLE exchange_rate_revisions
		ADD CONSTRAINT ck_exchange_rate_revisions_rate_type_known
		CHECK (rate_type in ({_RATE_TYPES}));
	END IF;
END $$""",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE exchange_rate_revisions DROP CONSTRAINT IF EXISTS ck_exchange_rate_revisions_rate_type_known",
    "ALTER TABLE exchange_rates DROP CONSTRAINT IF EXISTS ck_exchange_rates_rate_type_known",
    "ALTER TABLE workspace_fx_policies DROP CONSTRAINT IF EXISTS ck_workspace_fx_policies_settlement_rate_type_required",
    "ALTER TABLE workspace_fx_policies DROP CONSTRAINT IF EXISTS ck_workspace_fx_policies_accounting_rate_type_required",
    "ALTER TABLE workspace_fx_policies DROP CONSTRAINT IF EXISTS ck_workspace_fx_policies_allowed_rate_types_present",
    "ALTER TABLE workspace_fx_policies DROP CONSTRAINT IF EXISTS ck_workspace_fx_policies_valuation_purpose_known",
    """ALTER TABLE workspace_fx_policies
	DROP COLUMN IF EXISTS settlement_configured,
	DROP COLUMN IF EXISTS accounting_configured,
	DROP COLUMN IF EXISTS allow_indicative,
	DROP COLUMN IF EXISTS allow_triangulation,
	DROP COLUMN IF EXISTS allowed_rate_types,
	DROP COLUMN IF EXISTS default_valuation_purpose""",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
