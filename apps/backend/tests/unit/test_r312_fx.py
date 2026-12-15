"""R3.12 rate meaning, valuation purpose, and triangulation prohibition."""

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
import pytest

from relay.fx.convert import convert_amount
from relay.fx.errors import FxError
from relay.fx.memory import MemoryRateBook
from relay.fx.policy import RatePolicy, provider_order
from relay.fx.provider import RateQuote
from relay.fx.service import DatabaseRateBook
from relay.fx.store import persist_quote
from relay.fx.valuation import (
    TRIANGULATION_STATUS,
    accept_rate,
    detect_explicit_purpose,
    gate_purpose,
    stored_rate_type,
    validate_policy_update,
)
from relay.structured.evaluation.ground_truth_r312 import indicative_usd_for_qar


def _quote(base, quote, rate, on, *, provider="frankfurter", rate_type="reference", selection="preferred"):
    return RateQuote(
        base_currency=base,
        quote_currency=quote,
        rate=Decimal(rate),
        requested_date=on,
        observation_date=on,
        provider=provider,
        rate_type=rate_type,
        fetched_at=datetime(2026, 12, 14, tzinfo=timezone.utc),
        selection=selection,
    )


def test_stored_meanings_stay_distinct():
    assert stored_rate_type("reference") == "reference"
    assert stored_rate_type("official_buy") == "official_buy"
    assert stored_rate_type("official_buy") != "settlement"
    assert stored_rate_type("reference") != "accounting_approved"
    with pytest.raises(FxError) as exc:
        stored_rate_type("mid_market")
    assert exc.value.code == "rate_type_incompatible"


def test_persist_refuses_to_reclassify_an_official_buy_rate():
    existing = SimpleNamespace(rate_type="official_buy")

    class Session:
        def scalar(self, *_args, **_kwargs):
            return existing

    with pytest.raises(FxError) as exc:
        persist_quote(Session(), _quote("USD", "QAR", "3.64", date(2025, 1, 2), provider="qcb", rate_type="settlement"))
    assert exc.value.code == "rate_type_incompatible"
    assert existing.rate_type == "official_buy"


def test_reference_rate_is_not_accepted_as_accounting_or_settlement():
    policy = RatePolicy(accounting_configured=True, settlement_configured=True, allowed_rate_types=frozenset({
        "reference", "official_buy", "official_buy_cross", "accounting_approved", "settlement",
    }))
    accounting = accept_rate(
        purpose="accounting",
        policy=policy,
        mode="historical",
        rate_type="reference",
        provider="frankfurter",
        derived=False,
        observation_date=date(2025, 1, 2),
        as_of=date(2025, 1, 2),
    )
    settlement = accept_rate(
        purpose="settlement",
        policy=policy,
        mode="historical",
        rate_type="official_buy",
        provider="qcb",
        derived=False,
        observation_date=date(2025, 1, 2),
        as_of=date(2025, 1, 2),
    )
    assert accounting.outcome == "rate_type_incompatible"
    assert accounting.suitable is False
    assert "reference" in accounting.rate_types
    assert settlement.outcome == "rate_type_incompatible"
    assert "official_buy" in settlement.rate_types


def test_default_policy_preserves_reporting_and_refuses_privileged_purposes():
    policy = RatePolicy()
    assert gate_purpose("management_reporting", policy, mode="historical") is None
    assert gate_purpose("informational", policy, mode="current") is None
    assert gate_purpose("financial_reporting", policy, mode="historical") is None
    accounting = gate_purpose("accounting", policy, mode="historical")
    settlement = gate_purpose("settlement", policy, mode="historical")
    assert accounting is not None and accounting.outcome == "policy_missing"
    assert settlement is not None and settlement.outcome == "policy_missing"
    assert "accounting" in accounting.message
    assert "settlement" in settlement.message
    assert detect_explicit_purpose("What is the accounting value of 2025 expenditure?") == "accounting"
    assert detect_explicit_purpose("What is the settlement amount for the supplier?") == "settlement"
    assert detect_explicit_purpose("Show 2025 transaction expenditure in USD.") is None
    assert detect_explicit_purpose("Show the accounting department expenditure in USD.") is None


def test_invalid_policy_does_not_weaken_validation():
    with pytest.raises(FxError):
        validate_policy_update(
            allow_triangulation=True,
            default_purpose="management_reporting",
            allowed_rate_types=frozenset({"reference", "official_buy"}),
            accounting_configured=False,
            settlement_configured=False,
        )
    with pytest.raises(FxError):
        validate_policy_update(
            allow_triangulation=False,
            default_purpose="not_a_purpose",
            allowed_rate_types=frozenset({"reference"}),
            accounting_configured=False,
            settlement_configured=False,
        )
    blocked = gate_purpose("not_a_purpose", RatePolicy(), mode="historical")
    assert blocked is not None
    assert blocked.outcome == "unsupported"


def test_missing_policy_does_not_imply_approval():
    decision = gate_purpose("accounting", RatePolicy(), mode="historical")
    assert decision is not None
    assert decision.suitable is False
    assert decision.outcome == "policy_missing"


def test_indicative_qar_conversion_matches_independent_decimal():
    expected = indicative_usd_for_qar("100000")
    assert expected == Decimal("27472.53")
    book = MemoryRateBook([
        _quote("QAR", "USD", str(Decimal(1) / Decimal("3.64")), date(2026, 12, 14), provider="qcb", rate_type="official_buy"),
    ])
    converted = convert_amount(
        Decimal("100000"),
        "QAR",
        "USD",
        mode="current",
        book=book,
        today=date(2026, 12, 14),
    )
    assert converted.converted_amount == expected
    assert converted.rate_type == "official_buy"
    decision = accept_rate(
        purpose="informational",
        policy=RatePolicy(),
        mode="current",
        rate_type=converted.rate_type,
        provider=converted.provider,
        derived=converted.derived,
        observation_date=converted.observation_date,
        as_of=None,
    )
    assert decision.outcome == "approved_with_disclosure"
    assert decision.indicative is True
    assert "settlement" in decision.message


def test_observation_outside_the_window_is_rejected():
    decision = accept_rate(
        purpose="management_reporting",
        policy=RatePolicy(),
        mode="historical",
        rate_type="reference",
        provider="frankfurter",
        derived=False,
        observation_date=date(2025, 1, 1),
        as_of=date(2025, 1, 20),
    )
    assert decision.outcome == "observation_too_old"


def test_provider_order_still_routes_qar_and_eur_separately():
    both = {"frankfurter", "qcb"}
    policy = RatePolicy()
    assert provider_order("QAR", "USD", policy, available=both) == (("qcb", "coverage"),)
    assert provider_order("EUR", "USD", policy, available=both) == (("frankfurter", "preferred"),)
    assert TRIANGULATION_STATUS == "prohibited"


def test_qar_sgd_is_not_triangulated_even_when_both_legs_exist(monkeypatch):
    def load_quote(_session, base, quote, _day, *, provider):
        if provider == "qcb" and {base, quote} == {"USD", "QAR"}:
            return _quote(base, quote, "3.64", date(2025, 6, 2), provider="qcb", rate_type="official_buy")
        if provider == "frankfurter" and base == "USD" and quote == "SGD":
            return _quote("USD", "SGD", "1.30", date(2025, 6, 2), provider="frankfurter", rate_type="reference")
        return None

    monkeypatch.setattr("relay.fx.service.load_quote", load_quote)
    monkeypatch.setattr("relay.fx.service.load_on_or_before", lambda *args, **kwargs: None)
    monkeypatch.setattr("relay.fx.service.load_latest_quote", lambda *args, **kwargs: None)
    monkeypatch.setattr("relay.fx.service.persist_quote", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("stored")))
    book = DatabaseRateBook(
        object(),
        providers={"frankfurter": object(), "qcb": object()},
        policy=RatePolicy(allow_triangulation=True),
    )
    assert book.quote("QAR", "SGD", date(2025, 6, 2), allow_refresh=False) is None


def test_same_provider_cross_is_labelled_derived(monkeypatch):
    def load_on_or_before(_session, base, quote, day, *, provider):
        if provider == "frankfurter" and base == "EUR" and quote == "USD":
            return _quote("EUR", "USD", "1.10", day, provider="frankfurter")
        if provider == "frankfurter" and base == "EUR" and quote == "GBP":
            return _quote("EUR", "GBP", "0.85", day, provider="frankfurter")
        return None

    monkeypatch.setattr("relay.fx.service.load_quote", lambda *args, **kwargs: None)
    monkeypatch.setattr("relay.fx.service.load_on_or_before", load_on_or_before)
    monkeypatch.setattr("relay.fx.service.load_latest_quote", lambda *args, **kwargs: None)
    found = DatabaseRateBook(
        object(),
        providers={"frankfurter": object()},
        policy=RatePolicy(),
    ).quote("GBP", "USD", date(2025, 6, 2), allow_refresh=False)
    assert found is not None
    assert found.provider == "frankfurter"
    assert found.derived is True
    assert found.pivot_currency == "EUR"
    assert found.rate == Decimal("1.10") / Decimal("0.85")

