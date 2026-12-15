"""In-memory rate book for tests. Production uses DatabaseRateBook."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from relay.fx.convert import IDENTITY_PROVIDER
from relay.fx.provider import RateQuote


class MemoryRateBook:
    def __init__(self, quotes: list[RateQuote] | tuple[RateQuote, ...] = ()) -> None:
        self._quotes = list(quotes)

    def add(self, quote: RateQuote) -> None:
        self._quotes.append(quote)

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
                fetched_at=datetime.now(timezone.utc),
            )
        for item in self._quotes:
            if (
                item.base_currency == base_currency
                and item.quote_currency == quote_currency
                and item.observation_date == rate_date
            ):
                return item
        return None

    def latest_quote(self, base_currency: str, quote_currency: str) -> RateQuote | None:
        if base_currency == quote_currency:
            today = date.today()
            return self.quote(base_currency, quote_currency, today)
        matches = [
            item
            for item in self._quotes
            if item.base_currency == base_currency and item.quote_currency == quote_currency
        ]
        if not matches:
            return None
        return max(matches, key=lambda item: item.observation_date)
