"""Historical FX rates and workspace reporting currency.

Revision ID: 0012_fx_reporting
Revises: 0011_workspace_governance
Create Date: 2026-12-14

Additive tables only. Existing datasets and currency metadata are untouched.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012_fx_reporting"
down_revision: str | Sequence[str] | None = "0011_workspace_governance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE exchange_rates (
	id UUID NOT NULL,
	base_currency VARCHAR(3) NOT NULL,
	quote_currency VARCHAR(3) NOT NULL,
	rate NUMERIC(24, 12) NOT NULL,
	rate_date DATE NOT NULL,
	provider VARCHAR(64) NOT NULL,
	provider_reference_date DATE NOT NULL,
	rate_type VARCHAR(32) DEFAULT 'reference' NOT NULL,
	fetched_at TIMESTAMP WITH TIME ZONE NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_exchange_rates PRIMARY KEY (id),
	CONSTRAINT ck_exchange_rates_base_currency_iso CHECK (base_currency ~ '^[A-Z]{3}$'),
	CONSTRAINT ck_exchange_rates_quote_currency_iso CHECK (quote_currency ~ '^[A-Z]{3}$'),
	CONSTRAINT ck_exchange_rates_rate_positive CHECK (rate > 0),
	CONSTRAINT ck_exchange_rates_provider_present CHECK (length(btrim(provider)) > 0),
	CONSTRAINT ck_exchange_rates_rate_type_present CHECK (length(btrim(rate_type)) > 0),
	CONSTRAINT uq_exchange_rates_pair_date_provider UNIQUE (base_currency, quote_currency, rate_date, provider)
)""",
    """CREATE INDEX ix_exchange_rates_rate_date ON exchange_rates (rate_date)""",
    """CREATE INDEX ix_exchange_rates_provider ON exchange_rates (provider)""",
    """CREATE TABLE exchange_rate_revisions (
	id UUID NOT NULL,
	exchange_rate_id UUID NOT NULL,
	base_currency VARCHAR(3) NOT NULL,
	quote_currency VARCHAR(3) NOT NULL,
	rate NUMERIC(24, 12) NOT NULL,
	rate_date DATE NOT NULL,
	provider VARCHAR(64) NOT NULL,
	provider_reference_date DATE NOT NULL,
	rate_type VARCHAR(32) NOT NULL,
	fetched_at TIMESTAMP WITH TIME ZONE NOT NULL,
	superseded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_exchange_rate_revisions PRIMARY KEY (id),
	CONSTRAINT ck_exchange_rate_revisions_rate_positive CHECK (rate > 0),
	CONSTRAINT fk_exchange_rate_revisions_rate FOREIGN KEY(exchange_rate_id) REFERENCES exchange_rates (id) ON DELETE CASCADE
)""",
    """CREATE INDEX ix_exchange_rate_revisions_rate_id ON exchange_rate_revisions (exchange_rate_id)""",
    """CREATE TABLE workspace_reporting_currencies (
	workspace_id UUID NOT NULL,
	currency_code VARCHAR(3) NOT NULL,
	configured_by VARCHAR(128) DEFAULT 'workspace_admin' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_workspace_reporting_currencies PRIMARY KEY (workspace_id),
	CONSTRAINT ck_workspace_reporting_currencies_currency_code_iso CHECK (currency_code ~ '^[A-Z]{3}$'),
	CONSTRAINT fk_workspace_reporting_currencies_workspace FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE
)""",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP TABLE IF EXISTS workspace_reporting_currencies",
    "DROP TABLE IF EXISTS exchange_rate_revisions",
    "DROP TABLE IF EXISTS exchange_rates",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
