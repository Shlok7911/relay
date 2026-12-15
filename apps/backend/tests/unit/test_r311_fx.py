"""R3.11 provider, selection, completeness, and frozen QCB calendar checks."""

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from relay.fx.convert import convert_amount
from relay.fx.errors import FxError
from relay.fx.ingest import ingest_latest_rates
from relay.fx.memory import MemoryRateBook
from relay.fx.policy import RatePolicy, provider_order
from relay.fx.provider import RateQuote
from relay.fx.qcb import QcbProvider
from relay.fx.service import DatabaseRateBook
from relay.structured.evaluation.ground_truth_r311 import qcb_observation
from relay.structured.query.fx_answer import convert_executed_rows


def _quote(base, quote, rate, on, *, provider="qcb", rate_type="official_buy", selection="coverage"):
    return RateQuote(
        base_currency=base,
        quote_currency=quote,
        rate=Decimal(rate),
        requested_date=on,
        observation_date=on,
        provider=provider,
        rate_type=rate_type,
        fetched_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        selection=selection,
    )


class _Response:
    def __init__(self, payload: str, status: int = 200):
        self.status = status
        self._payload = payload.encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _batch(day: str = "2025-01-06T06:00:00Z") -> str:
    rows = []
    codes = [("EUR", "3.7579", 10), ("GBP", "4.5335", 11), ("USD", "3.64", 12)]
    for code, amount, row_id in codes:
        stamp = "1980-06-14T00:00:00Z" if code == "USD" else day
        rows.append(
            '{"ID": %s, "CURR_CODE": "%s", "RATE_AMOUT": %s, "RATE_DATETIME": "%s"}' % (row_id, code, amount, stamp)
        )
    return '{"d": {"results": [%s]}}' % ", ".join(rows)


def test_qcb_reads_published_usd_peg_and_rejects_bad_payloads():
    provider = QcbProvider(opener=lambda request, timeout=0: _Response(_batch()), max_retries=0)
    latest = provider.get_latest_rate("QAR", "USD")
    assert latest.rate == Decimal(1) / Decimal("3.64")
    assert latest.observation_date == date(2025, 1, 6)
    assert latest.provider == "qcb"
    assert latest.rate_type == "official_buy"
    usd = provider.get_rate("USD", "QAR", date(2025, 1, 6))
    assert usd.rate == Decimal("3.64")
    with pytest.raises(FxError) as unsupported:
        provider.get_rate("USD", "JPY", date(2025, 1, 6))
    assert unsupported.value.code == "unsupported_currency"
    with pytest.raises(FxError) as future:
        provider.get_rate("USD", "QAR", date(2099, 1, 1))
    assert future.value.code == "future_rate"

    def html(request, timeout=0):
        return _Response("<!DOCTYPE html><title>error</title>")

    with pytest.raises(FxError) as invalid:
        QcbProvider(opener=html, max_retries=0).get_latest_rates()
    assert invalid.value.code == "invalid_provider_response"

    def negative(request, timeout=0):
        return _Response(
            '{"d":{"results":[{"ID":1,"CURR_CODE":"EUR","RATE_AMOUT":-1,"RATE_DATETIME":"2025-01-06T06:00:00Z"}]}}'
        )

    with pytest.raises(FxError) as bad_rate:
        QcbProvider(opener=negative, max_retries=0).get_latest_rates()
    assert bad_rate.value.code == "invalid_provider_response"


def test_qcb_missing_publication_is_not_invented():
    provider = QcbProvider(opener=lambda request, timeout=0: _Response(_batch()), max_retries=0)
    with pytest.raises(FxError) as missing:
        provider.get_rate("USD", "QAR", date(2025, 1, 4))
    assert missing.value.code == "missing_rate"


def test_provider_order_does_not_blend_and_fallback_is_explicit():
    both = {"frankfurter", "qcb"}
    preferred = RatePolicy()
    assert provider_order("EUR", "USD", preferred, available=both) == (("frankfurter", "preferred"),)
    assert provider_order("QAR", "USD", preferred, available=both) == (("qcb", "coverage"),)
    fallback = RatePolicy(allow_fallback=True)
    assert provider_order("EUR", "USD", fallback, available=both) == (
        ("frankfurter", "preferred"),
        ("qcb", "fallback"),
    )
    qcb_first = RatePolicy(preferred_provider="qcb")
    assert provider_order("EUR", "USD", qcb_first, available=both) == (("qcb", "preferred"),)


def test_database_book_fallback_is_labelled(monkeypatch):
    monkeypatch.setattr("relay.fx.service.load_quote", lambda *args, **kwargs: None)
    monkeypatch.setattr("relay.fx.service.load_on_or_before", lambda *args, **kwargs: None)
    monkeypatch.setattr("relay.fx.service.load_latest_quote", lambda *args, **kwargs: None)
    monkeypatch.setattr("relay.fx.service.persist_quote", lambda *args, **kwargs: "inserted")

    class Down:
        def get_rate(self, base, quote, rate_date):
            raise FxError("provider_unavailable", "Frankfurter is down.")

    class Up:
        def get_rate(self, base, quote, rate_date):
            return _quote(base, quote, "1.2", rate_date, provider="qcb", selection="preferred")

    open_policy = RatePolicy(allow_fallback=True)
    found = DatabaseRateBook(
        object(),
        providers={"frankfurter": Down(), "qcb": Up()},
        policy=open_policy,
    ).quote("EUR", "USD", date(2025, 1, 8), allow_refresh=True)
    assert found is not None
    assert found.provider == "qcb"
    assert found.selection == "fallback"
    closed = DatabaseRateBook(
        object(),
        providers={"frankfurter": Down(), "qcb": Up()},
        policy=RatePolicy(),
    ).quote("EUR", "USD", date(2025, 1, 8), allow_refresh=True)
    assert closed is None


def test_qar_uses_coverage_routing_without_calling_frankfurter(monkeypatch):
    monkeypatch.setattr("relay.fx.service.load_quote", lambda *args, **kwargs: None)
    monkeypatch.setattr("relay.fx.service.load_on_or_before", lambda *args, **kwargs: None)
    monkeypatch.setattr("relay.fx.service.load_latest_quote", lambda *args, **kwargs: None)
    monkeypatch.setattr("relay.fx.service.persist_quote", lambda *args, **kwargs: "inserted")
    calls = []

    class Down:
        def get_rate(self, base, quote, rate_date):
            calls.append("frankfurter")
            raise FxError("provider_unavailable", "down")

    class Up:
        def get_rate(self, base, quote, rate_date):
            calls.append("qcb")
            return _quote("QAR", "USD", str(Decimal(1) / Decimal("3.64")), rate_date)

    found = DatabaseRateBook(
        object(),
        providers={"frankfurter": Down(), "qcb": Up()},
        policy=RatePolicy(),
    ).quote("QAR", "USD", date(2025, 1, 6), allow_refresh=True)
    assert calls == ["qcb"]
    assert found is not None
    assert found.selection == "coverage"


def test_historical_qar_uses_previous_publication_not_a_future_one():
    assert qcb_observation(date(2025, 5, 18)) == date(2025, 5, 14)
    assert qcb_observation(date(2020, 1, 1)) is None
    book = MemoryRateBook([_quote("QAR", "USD", str(Decimal(1) / Decimal("3.64")), date(2025, 5, 14))])
    converted = convert_amount(
        Decimal("364.00"),
        "QAR",
        "USD",
        mode="historical",
        book=book,
        as_of=date(2025, 5, 18),
        today=date(2026, 12, 14),
    )
    assert converted.converted_amount == Decimal("100.00")
    assert converted.observation_date == date(2025, 5, 14)
    assert converted.lookback_used is True
    with pytest.raises(FxError) as missing:
        convert_amount(
            Decimal("10"),
            "QAR",
            "USD",
            mode="historical",
            book=MemoryRateBook([_quote("QAR", "USD", "0.27", date(2025, 6, 1))]),
            as_of=date(2025, 5, 18),
            today=date(2026, 12, 14),
        )
    assert missing.value.code == "missing_rate"


def test_partial_total_keeps_exclusions_when_grouped():
    book = MemoryRateBook([_quote("GBP", "USD", "1.25", date(2025, 1, 8), provider="frankfurter", rate_type="reference", selection="preferred")])
    understanding = SimpleNamespace(
        reporting_currency="USD",
        conversion_mode="historical",
        period_end=None,
        grain=None,
        group_by=("department",),
        filters=[],
        reporting_origin=None,
    )
    binding = SimpleNamespace(
        date_column=SimpleNamespace(source_name="transaction_date"),
        label="transaction expenditure",
        dataset_label="Transactions",
        table=SimpleNamespace(version_number=1),
        period_year=None,
        period_quarter=None,
        fixed_currency=None,
    )
    rows, _columns, provenance, answer, excluded = convert_executed_rows(
        [
            {"total_amount": "10", "currency_code": "GBP", "department": "Engineering", "fx_date": "2025-01-08", "source_row_count": 2},
            {"total_amount": "3.64", "currency_code": "QAR", "department": "Finance", "fx_date": "2025-01-08", "source_row_count": 1},
        ],
        understanding,
        binding,
        book,
        today=date(2026, 12, 14),
        allow_refresh=False,
    )
    assert excluded == 1
    assert provenance.complete is False
    assert provenance.source_row_count == 3
    assert provenance.converted_row_count == 2
    assert provenance.excluded_row_count == 1
    assert rows[0]["total_amount"] == "12.50"
    assert "not the complete expenditure total" in answer
    assert "QAR" in answer
    assert any(item.currency == "QAR" and item.excluded for item in provenance.original_breakdown)


def test_ingest_records_missing_pairs_without_a_second_provider_overwrite():
    class Bag:
        def __init__(self):
            self.rows = []

        def add(self, row):
            self.rows.append(row)

        def flush(self):
            return None

    class Provider:
        name = "qcb"

        def published_currencies(self):
            return frozenset({"USD", "EUR"})

        def get_latest_rates(self, base_currency="QAR"):
            return (_quote("EUR", "QAR", "3.75", date(2025, 1, 6)),)

    seen = {}

    def persist(session, quote):
        key = (quote.provider, quote.base_currency, quote.quote_currency, quote.observation_date)
        seen[key] = quote.rate
        return "inserted"

    from relay.fx import ingest as ingest_module

    original = ingest_module.persist_quote
    ingest_module.persist_quote = persist
    try:
        report = ingest_latest_rates(Bag(), provider=Provider())
    finally:
        ingest_module.persist_quote = original
    assert report.missing_pairs == ["USD"]
    assert report.status == "partial"
    assert ("qcb", "EUR", "QAR", date(2025, 1, 6)) in seen
    assert ("qcb", "QAR", "EUR", date(2025, 1, 6)) not in seen
