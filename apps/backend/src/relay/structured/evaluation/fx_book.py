"""Frozen Frankfurter observations for evaluation. Not the production converter."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from relay.fx.convert import IDENTITY_PROVIDER, MAX_LOOKBACK_DAYS
from relay.fx.provider import RateQuote
from relay.structured.evaluation.ground_truth_fx import _RATES, observation_on_or_before


class FixtureRateBook:
    def quote(
        self,
        base_currency: str,
        quote_currency: str,
        rate_date: date,
        *,
        allow_refresh: bool = False,
    ) -> RateQuote | None:
        del allow_refresh
        if base_currency == quote_currency:
            return RateQuote(
                base_currency=base_currency,
                quote_currency=quote_currency,
                rate=Decimal("1"),
                requested_date=rate_date,
                observation_date=rate_date,
                provider=IDENTITY_PROVIDER,
                rate_type="identity",
                fetched_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            )
        day = observation_on_or_before(rate_date)
        if day is None:
            return None
        table = _RATES[day]
        if base_currency not in table or quote_currency not in table:
            return None
        if (rate_date - day).days > MAX_LOOKBACK_DAYS:
            return None
        return RateQuote(
            base_currency=base_currency,
            quote_currency=quote_currency,
            rate=table[quote_currency] / table[base_currency],
            requested_date=rate_date,
            observation_date=day,
            provider="frankfurter",
            rate_type="reference",
            fetched_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )

    def latest_quote(self, base_currency: str, quote_currency: str) -> RateQuote | None:
        latest = max(_RATES)
        return self.quote(base_currency, quote_currency, latest)
