"""Frozen Frankfurter plus Qatar Central Bank observations for R3.11 grading."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from relay.fx.provider import RateQuote
from relay.structured.evaluation.fx_book import FixtureRateBook
from relay.structured.evaluation.ground_truth_r311 import QCB_QAR_PER_USD, QCB_USD_PER_QAR, qcb_observation

_FETCHED = datetime(2026, 12, 14, tzinfo=timezone.utc)


class GovernedFixtureBook:
    """Routes QAR/USD to the frozen QCB peg and every other pair to Frankfurter."""

    def __init__(self) -> None:
        self._frankfurter = FixtureRateBook()

    def quote(
        self,
        base_currency: str,
        quote_currency: str,
        rate_date: date,
        *,
        allow_refresh: bool = False,
    ) -> RateQuote | None:
        del allow_refresh
        qar = _qar_quote(base_currency, quote_currency, rate_date)
        if base_currency == "QAR" or quote_currency == "QAR":
            return qar
        return self._frankfurter.quote(base_currency, quote_currency, rate_date)

    def latest_quote(self, base_currency: str, quote_currency: str) -> RateQuote | None:
        if base_currency == "QAR" or quote_currency == "QAR":
            return _qar_quote(base_currency, quote_currency, date(2026, 12, 14))
        return self._frankfurter.latest_quote(base_currency, quote_currency)


def _qar_quote(base: str, quote: str, rate_date: date) -> RateQuote | None:
    if base == quote:
        return None
    observed = qcb_observation(rate_date)
    if observed is None:
        return None
    if base == "QAR" and quote == "USD":
        rate = QCB_USD_PER_QAR
        rate_type = "official_buy"
    elif base == "USD" and quote == "QAR":
        rate = QCB_QAR_PER_USD
        rate_type = "official_buy"
    else:
        return None
    return RateQuote(
        base_currency=base,
        quote_currency=quote,
        rate=rate,
        requested_date=rate_date,
        observation_date=observed,
        provider="qcb",
        rate_type=rate_type,
        fetched_at=_FETCHED,
        selection="coverage",
    )
