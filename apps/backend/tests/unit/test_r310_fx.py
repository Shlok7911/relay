"""R3.10 FX provider, conversion engine, and ingestion behaviour."""

from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO

import pytest

from relay.fx.convert import convert_amount
from relay.fx.errors import FxError
from relay.fx.ingest import ingest_latest_rates
from relay.fx.memory import MemoryRateBook
from relay.fx.provider import FrankfurterProvider, RateQuote
from relay.fx.store import persist_quote  # noqa: F401


def _quote(base, quote, rate, on, *, provider="frankfurter"):
    return RateQuote(
        base_currency=base,
        quote_currency=quote,
        rate=Decimal(rate),
        requested_date=on,
        observation_date=on,
        provider=provider,
        rate_type="reference",
        fetched_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


class _FakeResponse:
    def __init__(self, payload, status=200):
        self.status = status
        self._payload = payload if isinstance(payload, bytes) else payload.encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_frankfurter_valid_pair():
    calls = []

    def opener(request, timeout=0):
        calls.append((request.full_url, timeout))
        return _FakeResponse('{"amount":1.0,"base":"GBP","date":"2025-01-08","rates":{"USD":1.2333}}')

    provider = FrankfurterProvider(opener=opener, max_retries=0)
    quote = provider.get_rate("gbp", "usd", date(2025, 1, 8))
    assert quote.rate == Decimal("1.2333")
    assert quote.observation_date == date(2025, 1, 8)
    assert quote.rate_type == "reference"
    assert quote.provider == "frankfurter"
    assert "timeout=" not in str(calls[0])


def test_frankfurter_invalid_json_and_non_positive_rate():
    def bad_json(request, timeout=0):
        return _FakeResponse("not-json")

    with pytest.raises(FxError) as invalid:
        FrankfurterProvider(opener=bad_json, max_retries=0).get_latest_rate("EUR", "USD")
    assert invalid.value.code == "invalid_provider_response"

    def negative(request, timeout=0):
        return _FakeResponse('{"base":"EUR","date":"2025-01-08","rates":{"USD":0}}')

    with pytest.raises(FxError) as zero:
        FrankfurterProvider(opener=negative, max_retries=0).get_latest_rate("EUR", "USD")
    assert zero.value.code == "invalid_provider_response"


def test_frankfurter_missing_currency_and_http_error():
    def missing(request, timeout=0):
        return _FakeResponse('{"base":"USD","date":"2025-01-08","rates":{"GBP":0.8}}')

    with pytest.raises(FxError) as unsupported:
        FrankfurterProvider(opener=missing, max_retries=0).get_rate("USD", "QAR", date(2025, 1, 8))
    assert unsupported.value.code == "unsupported_currency"

    from urllib.error import HTTPError

    def boom(request, timeout=0):
        raise HTTPError(request.full_url, 500, "err", hdrs=None, fp=BytesIO(b""))

    with pytest.raises(FxError) as unavailable:
        FrankfurterProvider(opener=boom, max_retries=0).get_latest_rate("EUR", "USD")
    assert unavailable.value.code == "provider_unavailable"


def test_frankfurter_timeout_retries():
    attempts = {"n": 0}

    def timeout(request, timeout=0):
        attempts["n"] += 1
        raise TimeoutError("timed out")

    with pytest.raises(FxError) as timed:
        FrankfurterProvider(opener=timeout, max_retries=2).get_latest_rate("EUR", "USD")
    assert timed.value.code == "provider_timeout"
    assert attempts["n"] == 3


def test_conversion_same_currency_historical_and_current():
    book = MemoryRateBook()
    same = convert_amount(Decimal("10.005"), "USD", "USD", mode="historical", book=book, as_of=date(2025, 1, 8), today=date(2026, 1, 1))
    assert same.converted_amount == Decimal("10.01")
    assert same.provider == "identity"
    current = convert_amount(Decimal("10"), "USD", "USD", mode="current", book=book, today=date(2026, 1, 1))
    assert current.converted_amount == Decimal("10.00")


def test_conversion_decimal_half_up_and_weekend_lookback():
    friday = date(2025, 1, 3)
    book = MemoryRateBook([_quote("GBP", "USD", "1.20", friday)])
    converted = convert_amount(
        Decimal("100.005"),
        "GBP",
        "USD",
        mode="historical",
        book=book,
        as_of=date(2025, 1, 5),
        today=date(2026, 1, 1),
    )
    assert converted.converted_amount == Decimal("120.01")
    assert converted.lookback_used is True
    assert converted.observation_date == friday


def test_conversion_missing_rate_and_no_future_rate():
    future = date(2025, 1, 10)
    book = MemoryRateBook([_quote("GBP", "USD", "1.5", future)])
    with pytest.raises(FxError) as missing:
        convert_amount(
            Decimal("10"),
            "GBP",
            "USD",
            mode="historical",
            book=book,
            as_of=date(2025, 1, 8),
            today=date(2026, 1, 1),
        )
    assert missing.value.code == "missing_rate"
    with pytest.raises(FxError) as lookback:
        convert_amount(
            Decimal("10"),
            "GBP",
            "USD",
            mode="historical",
            book=MemoryRateBook([_quote("GBP", "USD", "1.5", date(2024, 12, 1))]),
            as_of=date(2025, 1, 8),
            today=date(2026, 1, 1),
        )
    assert lookback.value.code == "missing_rate"


def test_jpy_minor_units():
    book = MemoryRateBook([_quote("USD", "JPY", "150.4", date(2025, 1, 8))])
    converted = convert_amount(
        Decimal("10.4"),
        "USD",
        "JPY",
        mode="historical",
        book=book,
        as_of=date(2025, 1, 8),
        today=date(2026, 1, 1),
    )
    assert converted.converted_amount == Decimal("1564")


def test_ingest_duplicate_and_correction(monkeypatch):
    quotes = [
        _quote("EUR", "USD", "1.10", date(2025, 1, 8)),
        _quote("EUR", "GBP", "0.84", date(2025, 1, 8)),
    ]
    seen: dict[tuple, object] = {}
    outcomes = []

    def persist(session, quote):
        key = (quote.base_currency, quote.quote_currency, quote.observation_date, quote.provider)
        previous = seen.get(key)
        if previous is None:
            seen[key] = quote.rate
            outcomes.append("inserted")
            return "inserted"
        if previous == quote.rate:
            outcomes.append("unchanged")
            return "unchanged"
        seen[key] = quote.rate
        outcomes.append("corrected")
        return "corrected"

    monkeypatch.setattr("relay.fx.ingest.persist_quote", persist)

    class _Provider:
        def get_latest_rates(self, base_currency="EUR"):
            return tuple(quotes)

    first = ingest_latest_rates(object(), provider=_Provider())
    assert first.inserted >= 2
    second = ingest_latest_rates(object(), provider=_Provider())
    assert second.unchanged >= 2
    quotes[0] = _quote("EUR", "USD", "1.11", date(2025, 1, 8))
    third = ingest_latest_rates(object(), provider=_Provider())
    assert third.corrected >= 1
    assert persist_quote.__name__ == "persist_quote"
