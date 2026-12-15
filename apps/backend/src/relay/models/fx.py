"""Historical FX observations and workspace reporting-currency configuration."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from relay.models.base import Base
from relay.models.structured import _created_at, _uuid_pk


class ExchangeRate(Base):
    """One provider observation for a currency pair on a calendar date.

    Historical rows are not overwritten by a different provider. A later
    correction from the same provider is copied to ``exchange_rate_revisions``
    before the current rate is updated.
    """

    __tablename__ = "exchange_rates"
    __table_args__ = (
        CheckConstraint("base_currency ~ '^[A-Z]{3}$'", name="base_currency_iso"),
        CheckConstraint("quote_currency ~ '^[A-Z]{3}$'", name="quote_currency_iso"),
        CheckConstraint("rate > 0", name="rate_positive"),
        CheckConstraint("length(btrim(provider)) > 0", name="provider_present"),
        CheckConstraint("length(btrim(rate_type)) > 0", name="rate_type_present"),
        CheckConstraint(
            "rate_type in ('reference', 'official_buy', 'official_sell', 'indicative', "
            "'settlement', 'accounting_approved', 'official_buy_cross', 'identity')",
            name="rate_type_known",
        ),
        UniqueConstraint(
            "base_currency",
            "quote_currency",
            "rate_date",
            "provider",
            name="uq_exchange_rates_pair_date_provider",
        ),
        Index("ix_exchange_rates_rate_date", "rate_date"),
        Index("ix_exchange_rates_provider", "provider"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    quote_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(24, 12), nullable=False)
    rate_date: Mapped[date] = mapped_column(Date, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_reference_date: Mapped[date] = mapped_column(Date, nullable=False)
    rate_type: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'reference'"))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ExchangeRateRevision(Base):
    """Superseded observation kept when a provider later corrects a rate."""

    __tablename__ = "exchange_rate_revisions"
    __table_args__ = (
        CheckConstraint("rate > 0", name="rate_positive"),
        CheckConstraint(
            "rate_type in ('reference', 'official_buy', 'official_sell', 'indicative', "
            "'settlement', 'accounting_approved', 'official_buy_cross', 'identity')",
            name="rate_type_known",
        ),
        ForeignKeyConstraint(
            ["exchange_rate_id"],
            ["exchange_rates.id"],
            name="fk_exchange_rate_revisions_rate",
            ondelete="CASCADE",
        ),
        Index("ix_exchange_rate_revisions_rate_id", "exchange_rate_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    exchange_rate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    quote_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(24, 12), nullable=False)
    rate_date: Mapped[date] = mapped_column(Date, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_reference_date: Mapped[date] = mapped_column(Date, nullable=False)
    rate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    superseded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WorkspaceReportingCurrency(Base):
    """Optional workspace default reporting currency. Never inferred."""

    __tablename__ = "workspace_reporting_currencies"
    __table_args__ = (
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_code_iso"),
        ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_workspace_reporting_currencies_workspace",
            ondelete="CASCADE",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    configured_by: Mapped[str] = mapped_column(String(128), nullable=False, server_default=text("'workspace_admin'"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class FxIngestionRun(Base):
    """One provider ingestion attempt. Credentials are never stored."""

    __tablename__ = "fx_ingestion_runs"
    __table_args__ = (
        CheckConstraint("length(btrim(provider)) > 0", name="provider_present"),
        CheckConstraint("status in ('succeeded', 'partial', 'failed')", name="status_known"),
        CheckConstraint("requested_pairs >= 0", name="requested_pairs_nonnegative"),
        CheckConstraint("fetched_pairs >= 0", name="fetched_pairs_nonnegative"),
        CheckConstraint("failed_requests >= 0", name="failed_requests_nonnegative"),
        Index("ix_fx_ingestion_runs_provider_started", "provider", "started_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    requested_pairs: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    fetched_pairs: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    missing_pairs: Mapped[str] = mapped_column(String(512), nullable=False, server_default=text("''"))
    failed_requests: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    observation_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    observation_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    error_summary: Mapped[str] = mapped_column(String(2000), nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = _created_at()


class WorkspaceFxPolicy(Base):
    """Optional workspace provider preference. Frankfurter stays the default."""

    __tablename__ = "workspace_fx_policies"
    __table_args__ = (
        CheckConstraint("preferred_provider in ('frankfurter', 'qcb')", name="preferred_provider_known"),
        CheckConstraint(
            "default_valuation_purpose in ("
            "'informational', 'management_reporting', 'financial_reporting', 'accounting', 'settlement')",
            name="valuation_purpose_known",
        ),
        CheckConstraint("length(btrim(allowed_rate_types)) > 0", name="allowed_rate_types_present"),
        CheckConstraint(
            "accounting_configured = false OR position('accounting_approved' in allowed_rate_types) > 0",
            name="accounting_rate_type_required",
        ),
        CheckConstraint(
            "settlement_configured = false OR position('settlement' in allowed_rate_types) > 0",
            name="settlement_rate_type_required",
        ),
        ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_workspace_fx_policies_workspace",
            ondelete="CASCADE",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    preferred_provider: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text("'frankfurter'"))
    allow_fallback: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    default_valuation_purpose: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'management_reporting'")
    )
    allowed_rate_types: Mapped[str] = mapped_column(
        String(256), nullable=False, server_default=text("'reference,official_buy,official_buy_cross'")
    )
    allow_triangulation: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    allow_indicative: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))
    accounting_configured: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    settlement_configured: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
