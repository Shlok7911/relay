"""Rate book over persisted observations, with explicit provider selection."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from relay.core.logging import get_logger
from relay.fx.convert import IDENTITY_PROVIDER, MAX_LOOKBACK_DAYS
from relay.fx.errors import FxError
from relay.fx.policy import RatePolicy, provider_order
from relay.fx.provider import FrankfurterProvider, FxProvider, RateQuote
from relay.fx.qcb import QcbProvider
from relay.fx.store import load_latest_quote, load_on_or_before, load_quote, persist_quote

logger = get_logger(__name__)
_PIVOT = {"frankfurter": "EUR", "qcb": "QAR"}


class DatabaseRateBook:
    """Stored rates first. Provider order comes from ``RatePolicy`` and is not blended."""

    def __init__(
        self,
        session: Session,
        *,
        provider: FxProvider | None = None,
        provider_name: str = "frankfurter",
        providers: dict[str, FxProvider] | None = None,
        policy: RatePolicy | None = None,
        allow_refresh: bool = True,
    ) -> None:
        self._session = session
        if providers is not None:
            self._providers = providers
        elif provider is not None:
            self._providers = {provider_name: provider}
        else:
            self._providers = {"frankfurter": FrankfurterProvider(), "qcb": QcbProvider()}
        self._policy = policy if policy is not None else RatePolicy(preferred_provider=provider_name)
        self._allow_refresh = allow_refresh

    def quote(
        self,
        base_currency: str,
        quote_currency: str,
        rate_date: date,
        *,
        allow_refresh: bool = False,
    ) -> RateQuote | None:
        if base_currency == quote_currency:
            return _identity(base_currency, rate_date)
        return self._select(base_currency, quote_currency, rate_date, latest=False, allow_refresh=allow_refresh)

    def latest_quote(self, base_currency: str, quote_currency: str) -> RateQuote | None:
        if base_currency == quote_currency:
            return _identity(base_currency, date.today())
        return self._select(base_currency, quote_currency, None, latest=True, allow_refresh=self._allow_refresh)

    def _select(
        self,
        base: str,
        quote: str,
        rate_date: date | None,
        *,
        latest: bool,
        allow_refresh: bool,
    ) -> RateQuote | None:
        order = provider_order(base, quote, self._policy, available=set(self._providers))
        for name, selection in order:
            found = self._lookup(name, base, quote, rate_date, latest=latest, allow_refresh=allow_refresh and self._allow_refresh)
            if found is None:
                continue
            if found.rate_type not in self._policy.allowed_rate_types and found.rate_type != "identity":
                if not self._policy.allow_fallback:
                    return None
                continue
            return replace(found, selection=selection)
        if self._policy.allow_triangulation:
            logger.info(
                "fx_triangulation_prohibited pair=%s/%s",
                base,
                quote,
            )
        return None

    def _lookup(
        self,
        name: str,
        base: str,
        quote: str,
        rate_date: date | None,
        *,
        latest: bool,
        allow_refresh: bool,
    ) -> RateQuote | None:
        if latest:
            direct = load_latest_quote(self._session, base, quote, provider=name)
            if direct is not None:
                return direct
            inverted = self._inverted_latest(name, base, quote)
            if inverted is not None:
                return inverted
            crossed = self._latest_cross(name, base, quote)
            if crossed is not None:
                return crossed
            if not allow_refresh:
                return None
            return self._refresh_latest(name, base, quote)
        assert rate_date is not None
        direct = load_quote(self._session, base, quote, rate_date, provider=name)
        if direct is not None:
            return direct
        inverted = self._inverted(name, base, quote, rate_date)
        if inverted is not None:
            return inverted
        crossed = self._cross(name, base, quote, rate_date)
        if crossed is not None:
            return crossed
        if not allow_refresh:
            return None
        return self._refresh(name, base, quote, rate_date)

    def _inverted(self, name: str, base: str, quote: str, rate_date: date) -> RateQuote | None:
        if name != "qcb":
            return None
        flipped = load_quote(self._session, quote, base, rate_date, provider=name)
        if flipped is None:
            return None
        return _invert(flipped, requested=rate_date)

    def _inverted_latest(self, name: str, base: str, quote: str) -> RateQuote | None:
        if name != "qcb":
            return None
        flipped = load_latest_quote(self._session, quote, base, provider=name)
        if flipped is None:
            return None
        return _invert(flipped, requested=flipped.observation_date)

    def _cross(self, name: str, base: str, quote: str, rate_date: date) -> RateQuote | None:
        pivot = _PIVOT.get(name, "EUR")
        if base == pivot or quote == pivot:
            return None
        left = _pivot_leg(self._session, name, pivot, quote, rate_date, latest=False)
        right = _pivot_leg(self._session, name, pivot, base, rate_date, latest=False)
        if left is None or right is None or left.observation_date != right.observation_date:
            return None
        if left.observation_date > rate_date or (rate_date - left.observation_date).days > MAX_LOOKBACK_DAYS:
            return None
        return _compose(base, quote, left, right, pivot=pivot)

    def _latest_cross(self, name: str, base: str, quote: str) -> RateQuote | None:
        pivot = _PIVOT.get(name, "EUR")
        if base == pivot or quote == pivot:
            return None
        left = _pivot_leg(self._session, name, pivot, quote, None, latest=True)
        right = _pivot_leg(self._session, name, pivot, base, None, latest=True)
        if left is None or right is None or left.observation_date != right.observation_date:
            return None
        return _compose(base, quote, left, right, pivot=pivot)

    def _refresh(self, name: str, base: str, quote: str, rate_date: date) -> RateQuote | None:
        provider = self._providers[name]
        try:
            fetched = provider.get_rate(base, quote, rate_date)
        except FxError as exc:
            logger.warning("fx_refresh_failed provider=%s code=%s pair=%s/%s date=%s", name, exc.code, base, quote, rate_date)
            if exc.code == "unsupported_currency":
                return None
            if exc.code == "missing_rate":
                return self._refresh_lookback(name, base, quote, rate_date)
            return None
        if fetched.provider != name:
            return None
        persist_quote(self._session, fetched)
        if fetched.observation_date > rate_date:
            return None
        return fetched

    def _refresh_lookback(self, name: str, base: str, quote: str, rate_date: date) -> RateQuote | None:
        provider = self._providers[name]
        for offset in range(1, MAX_LOOKBACK_DAYS + 1):
            candidate = rate_date - timedelta(days=offset)
            try:
                fetched = provider.get_rate(base, quote, candidate)
            except FxError:
                continue
            if fetched.provider != name or fetched.observation_date > rate_date:
                continue
            persist_quote(self._session, fetched)
            return fetched
        return None

    def _refresh_latest(self, name: str, base: str, quote: str) -> RateQuote | None:
        provider = self._providers[name]
        try:
            fetched = provider.get_latest_rate(base, quote)
        except FxError as exc:
            logger.warning("fx_latest_refresh_failed provider=%s code=%s", name, exc.code)
            return None
        if fetched.provider != name or fetched.observation_date > date.today():
            return None
        persist_quote(self._session, fetched)
        return fetched


def _pivot_leg(
    session: Session,
    provider: str,
    pivot: str,
    currency: str,
    rate_date: date | None,
    *,
    latest: bool,
) -> RateQuote | None:
    if latest:
        direct = load_latest_quote(session, pivot, currency, provider=provider)
        flipped = load_latest_quote(session, currency, pivot, provider=provider) if provider == "qcb" else None
    else:
        assert rate_date is not None
        direct = load_on_or_before(session, pivot, currency, rate_date, provider=provider)
        flipped = (
            load_on_or_before(session, currency, pivot, rate_date, provider=provider) if provider == "qcb" else None
        )
    if provider == "qcb" and flipped is not None and flipped.rate_type == "official_buy":
        requested = flipped.observation_date if latest or rate_date is None else rate_date
        return _invert(flipped, requested=requested)
    return direct


def _invert(quote: RateQuote, *, requested: date) -> RateQuote:
    return replace(
        quote,
        base_currency=quote.quote_currency,
        quote_currency=quote.base_currency,
        rate=Decimal("1") / quote.rate,
        requested_date=requested,
    )


def _compose(base: str, quote: str, left: RateQuote, right: RateQuote, *, pivot: str) -> RateQuote:
    """Same-provider pivot legs: quote_per_base = pivot_quote / pivot_base.

    The result stays on that provider and is marked derived. It is not stored,
    and it is never a cross-provider triangulation.
    """

    return RateQuote(
        base_currency=base,
        quote_currency=quote,
        rate=left.rate / right.rate,
        requested_date=left.requested_date,
        observation_date=left.observation_date,
        provider=left.provider,
        rate_type=left.rate_type,
        fetched_at=left.fetched_at,
        selection=left.selection,
        derived=True,
        derivation="same_provider_pivot",
        pivot_currency=pivot,
    )


def _identity(currency: str, rate_date: date) -> RateQuote:
    return RateQuote(
        base_currency=currency,
        quote_currency=currency,
        rate=Decimal("1"),
        requested_date=rate_date,
        observation_date=rate_date,
        provider=IDENTITY_PROVIDER,
        rate_type="identity",
        fetched_at=datetime.now(timezone.utc),
        selection="preferred",
    )
