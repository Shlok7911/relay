"""Persist Frankfurter observations. Same-provider corrections are audited."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from relay.fx.codes import ISO_4217, normalize_currency
from relay.fx.errors import FxError
from relay.fx.provider import RateQuote
from relay.fx.valuation import stored_rate_type
from relay.models.fx import ExchangeRate, ExchangeRateRevision


def persist_quote(session: Session, quote: RateQuote) -> str:
    """Insert or keep an observation. Returns inserted, unchanged, or corrected."""

    base = _iso(quote.base_currency)
    target = _iso(quote.quote_currency)
    rate_type = stored_rate_type(quote.rate_type)
    if quote.rate <= 0:
        raise FxError("invalid_rate", "An exchange rate must be a positive Decimal.")
    existing = session.scalar(
        select(ExchangeRate).where(
            ExchangeRate.base_currency == base,
            ExchangeRate.quote_currency == target,
            ExchangeRate.rate_date == quote.observation_date,
            ExchangeRate.provider == quote.provider,
        )
    )
    if existing is not None and existing.rate_type != rate_type:
        raise FxError(
            "rate_type_incompatible",
            f"Stored {existing.rate_type} for {base}/{target} on {quote.observation_date.isoformat()} "
            f"cannot be reclassified as {rate_type}.",
        )
    if existing is None:
        session.add(
            ExchangeRate(
                base_currency=base,
                quote_currency=target,
                rate=quote.rate,
                rate_date=quote.observation_date,
                provider=quote.provider,
                provider_reference_date=quote.observation_date,
                rate_type=rate_type,
                fetched_at=quote.fetched_at,
            )
        )
        session.flush()
        return "inserted"
    stored = Decimal(str(existing.rate))
    if stored == quote.rate and existing.provider_reference_date == quote.observation_date:
        return "unchanged"
    session.add(
        ExchangeRateRevision(
            exchange_rate_id=existing.id,
            base_currency=existing.base_currency,
            quote_currency=existing.quote_currency,
            rate=existing.rate,
            rate_date=existing.rate_date,
            provider=existing.provider,
            provider_reference_date=existing.provider_reference_date,
            rate_type=existing.rate_type,
            fetched_at=existing.fetched_at,
        )
    )
    existing.rate = quote.rate
    existing.provider_reference_date = quote.observation_date
    existing.rate_type = rate_type
    existing.fetched_at = quote.fetched_at
    session.flush()
    return "corrected"


def load_quote(
    session: Session,
    base_currency: str,
    quote_currency: str,
    rate_date: date,
    *,
    provider: str | None = None,
) -> RateQuote | None:
    base = normalize_currency(base_currency)
    target = normalize_currency(quote_currency)
    query = select(ExchangeRate).where(
        ExchangeRate.base_currency == base,
        ExchangeRate.quote_currency == target,
        ExchangeRate.rate_date == rate_date,
    )
    if provider:
        query = query.where(ExchangeRate.provider == provider)
    row = session.scalar(query)
    if row is None:
        return None
    return _as_quote(row, requested=rate_date)


def load_latest_quote(
    session: Session,
    base_currency: str,
    quote_currency: str,
    *,
    provider: str | None = None,
) -> RateQuote | None:
    base = normalize_currency(base_currency)
    target = normalize_currency(quote_currency)
    query = (
        select(ExchangeRate)
        .where(
            ExchangeRate.base_currency == base,
            ExchangeRate.quote_currency == target,
        )
        .order_by(ExchangeRate.rate_date.desc())
    )
    if provider:
        query = query.where(ExchangeRate.provider == provider)
    row = session.scalars(query).first()
    if row is None:
        return None
    return _as_quote(row, requested=row.rate_date)


def load_on_or_before(
    session: Session,
    base_currency: str,
    quote_currency: str,
    rate_date: date,
    *,
    provider: str | None = None,
) -> RateQuote | None:
    base = normalize_currency(base_currency)
    target = normalize_currency(quote_currency)
    query = (
        select(ExchangeRate)
        .where(
            ExchangeRate.base_currency == base,
            ExchangeRate.quote_currency == target,
            ExchangeRate.rate_date <= rate_date,
        )
        .order_by(ExchangeRate.rate_date.desc())
    )
    if provider:
        query = query.where(ExchangeRate.provider == provider)
    row = session.scalars(query).first()
    if row is None:
        return None
    return _as_quote(row, requested=rate_date)


def _as_quote(row: ExchangeRate, *, requested: date) -> RateQuote:
    return RateQuote(
        base_currency=row.base_currency,
        quote_currency=row.quote_currency,
        rate=Decimal(str(row.rate)),
        requested_date=requested,
        observation_date=row.provider_reference_date or row.rate_date,
        provider=row.provider,
        rate_type=row.rate_type,
        fetched_at=row.fetched_at,
    )


def _iso(value: str) -> str:
    code = normalize_currency(value)
    if code not in ISO_4217:
        raise FxError("unknown_currency", f"{value!r} is not a recognised ISO 4217 currency code.")
    return code
