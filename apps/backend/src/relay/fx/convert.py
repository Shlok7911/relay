"""Deterministic Decimal conversion. No floating-point monetary arithmetic."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal, Protocol

from relay.fx.codes import ISO_4217, minor_units, normalize_currency
from relay.fx.errors import FxError
from relay.fx.provider import RateQuote

ConversionMode = Literal["historical", "current"]
MAX_LOOKBACK_DAYS = 7
ROUNDING_POLICY = "half_up"
IDENTITY_PROVIDER = "identity"


class RateBook(Protocol):
    """Persisted observations, optionally refreshing a missing date once."""

    def quote(
        self,
        base_currency: str,
        quote_currency: str,
        rate_date: date,
        *,
        allow_refresh: bool = False,
    ) -> RateQuote | None: ...

    def latest_quote(self, base_currency: str, quote_currency: str) -> RateQuote | None: ...


@dataclass(frozen=True)
class ConvertedAmount:
    original_amount: Decimal
    original_currency: str
    converted_amount: Decimal
    target_currency: str
    rate: Decimal
    rate_date: date
    observation_date: date
    provider: str
    rate_type: str
    rounding_policy: str
    mode: ConversionMode
    lookback_used: bool
    selection: str = "preferred"
    derived: bool = False


def quantize_money(amount: Decimal, currency: str) -> Decimal:
    digits = minor_units(currency)
    quantum = Decimal("1") if digits == 0 else Decimal("1").scaleb(-digits)
    return amount.quantize(quantum, rounding=ROUND_HALF_UP)


def convert_amount(
    original_amount: Decimal,
    original_currency: str,
    target_currency: str,
    *,
    mode: ConversionMode,
    book: RateBook,
    as_of: date | None = None,
    today: date | None = None,
    allow_refresh: bool = False,
    round_result: bool = True,
) -> ConvertedAmount:
    """``converted = original * rate``. Displayed amounts are rounded half-up to the minor unit."""

    if not isinstance(original_amount, Decimal):
        raise TypeError("original_amount must be Decimal")
    source = _iso(original_currency)
    target = _iso(target_currency)
    current_day = today or date.today()
    if source == target:
        observation = current_day if mode == "current" else as_of or current_day
        converted_identity = quantize_money(original_amount, target) if round_result else original_amount
        return ConvertedAmount(
            original_amount=original_amount,
            original_currency=source,
            converted_amount=converted_identity,
            target_currency=target,
            rate=Decimal("1"),
            rate_date=observation,
            observation_date=observation,
            provider=IDENTITY_PROVIDER,
            rate_type="identity",
            rounding_policy=ROUNDING_POLICY,
            mode=mode,
            lookback_used=False,
            selection="preferred",
        )
    if mode == "historical":
        if as_of is None:
            raise FxError("rate_date_required", "Historical conversion needs the applicable source date.")
        if as_of > current_day:
            raise FxError("future_rate", "Historical conversion cannot use a future transaction date.")
        quote = _historical_quote(book, source, target, as_of, allow_refresh=allow_refresh)
        requested = as_of
    elif mode == "current":
        quote = book.latest_quote(source, target)
        if quote is None:
            raise FxError(
                "missing_rate",
                f"No current {source}/{target} reference rate is stored, and none was substituted.",
            )
        requested = quote.observation_date
        if requested > current_day:
            raise FxError("future_rate", "The latest stored observation is dated in the future and was not used.")
    else:
        raise FxError("unknown_conversion_mode", f"Unsupported conversion mode {mode!r}.")
    product = original_amount * quote.rate
    converted = quantize_money(product, target) if round_result else product
    return ConvertedAmount(
        original_amount=original_amount,
        original_currency=source,
        converted_amount=converted,
        target_currency=target,
        rate=quote.rate,
        rate_date=requested,
        observation_date=quote.observation_date,
        provider=quote.provider,
        rate_type=quote.rate_type,
        rounding_policy=ROUNDING_POLICY,
        mode=mode,
        lookback_used=quote.observation_date != requested and source != target,
        selection=quote.selection,
        derived=bool(getattr(quote, "derived", False)),
    )


def _historical_quote(
    book: RateBook,
    source: str,
    target: str,
    as_of: date,
    *,
    allow_refresh: bool,
) -> RateQuote:
    if source == target:
        return RateQuote(
            base_currency=source,
            quote_currency=target,
            rate=Decimal("1"),
            requested_date=as_of,
            observation_date=as_of,
            provider=IDENTITY_PROVIDER,
            rate_type="identity",
            fetched_at=quote_now(),
        )
    for offset in range(0, MAX_LOOKBACK_DAYS + 1):
        candidate = as_of - timedelta(days=offset)
        quote = book.quote(source, target, candidate, allow_refresh=allow_refresh and offset == 0)
        if quote is None:
            continue
        if quote.observation_date > as_of:
            continue
        if (as_of - quote.observation_date).days > MAX_LOOKBACK_DAYS:
            continue
        return quote
    raise FxError(
        "missing_rate",
        f"No {source}/{target} reference rate is available on {as_of.isoformat()} "
        f"or within the previous {MAX_LOOKBACK_DAYS} days. No later observation was used.",
    )


def quote_now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def _iso(value: str) -> str:
    code = normalize_currency(value)
    if code not in ISO_4217:
        raise FxError("unknown_currency", f"{value!r} is not a recognised ISO 4217 currency code.")
    return code
