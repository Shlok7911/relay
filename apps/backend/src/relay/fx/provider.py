"""FX provider abstraction and the Frankfurter HTTP adapter.

No API key is used. Another provider can implement ``FxProvider`` later.
This adapter never falls back to a different source.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from relay.fx.codes import ISO_4217, normalize_currency
from relay.fx.errors import FxError

DEFAULT_BASE_URL = "https://api.frankfurter.dev"
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_RETRIES = 2
_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_USER_AGENT = "RelayFX/1.0"


@dataclass(frozen=True)
class RateQuote:
    """One provider observation.

    ``rate`` is quote units per one base unit. ``rate_type`` is always a
    reference rate for Frankfurter — never a settlement or accounting rate.
    ``requested_date`` is what the caller asked for. ``observation_date`` is
    the date the provider actually published (weekends and holidays may differ).
    """

    base_currency: str
    quote_currency: str
    rate: Decimal
    requested_date: date | None
    observation_date: date
    provider: str
    rate_type: str
    fetched_at: datetime
    selection: str = "preferred"
    derived: bool = False
    derivation: str = ""
    pivot_currency: str = ""


class FxProvider(Protocol):
    name: str

    def get_supported_currencies(self) -> dict[str, str]: ...

    def get_rate(self, base_currency: str, quote_currency: str, rate_date: date) -> RateQuote: ...

    def get_latest_rate(self, base_currency: str, quote_currency: str) -> RateQuote: ...

    def get_latest_rates(self, base_currency: str = "EUR") -> tuple[RateQuote, ...]: ...


class FrankfurterProvider:
    name = "frankfurter"
    rate_type = "reference"

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        opener=None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._opener = opener

    def get_supported_currencies(self) -> dict[str, str]:
        payload = self._request("/v1/currencies")
        if not isinstance(payload, dict) or not payload:
            raise FxError("invalid_provider_response", "Frankfurter did not return a currency list.")
        found: dict[str, str] = {}
        for key, label in payload.items():
            code = normalize_currency(str(key))
            if code not in ISO_4217:
                continue
            found[code] = str(label)
        if not found:
            raise FxError("invalid_provider_response", "Frankfurter currency list had no recognised ISO 4217 codes.")
        return found

    def get_rate(self, base_currency: str, quote_currency: str, rate_date: date) -> RateQuote:
        return self._pair(base_currency, quote_currency, path=f"/v1/{rate_date.isoformat()}", requested=rate_date)

    def get_latest_rate(self, base_currency: str, quote_currency: str) -> RateQuote:
        return self._pair(base_currency, quote_currency, path="/v1/latest", requested=None)

    def get_latest_rates(self, base_currency: str = "EUR") -> tuple[RateQuote, ...]:
        base = _require_iso(base_currency)
        payload = self._request("/v1/latest", {"base": base})
        observation, fetched = _observation(payload)
        rates = _rates_map(payload)
        quotes = [
            RateQuote(
                base_currency=base,
                quote_currency=code,
                rate=value,
                requested_date=None,
                observation_date=observation,
                provider=self.name,
                rate_type=self.rate_type,
                fetched_at=fetched,
            )
            for code, value in sorted(rates.items())
            if code != base
        ]
        if not quotes:
            raise FxError("invalid_provider_response", "Frankfurter latest rates contained no usable quotes.")
        return tuple(quotes)

    def _pair(self, base_currency: str, quote_currency: str, *, path: str, requested: date | None) -> RateQuote:
        base = _require_iso(base_currency)
        quote = _require_iso(quote_currency)
        if base == quote:
            observation = requested or date.today()
            return RateQuote(
                base_currency=base,
                quote_currency=quote,
                rate=Decimal("1"),
                requested_date=requested,
                observation_date=observation,
                provider=self.name,
                rate_type=self.rate_type,
                fetched_at=datetime.now(timezone.utc),
            )
        payload = self._request(path, {"base": base, "symbols": quote})
        observation, fetched = _observation(payload)
        if requested is not None and observation > requested:
            raise FxError(
                "future_rate",
                f"Frankfurter returned observation {observation.isoformat()} after requested {requested.isoformat()}.",
            )
        rates = _rates_map(payload)
        if quote not in rates:
            raise FxError(
                "unsupported_currency",
                f"Frankfurter does not publish a {base}/{quote} reference rate on {observation.isoformat()}.",
            )
        return RateQuote(
            base_currency=base,
            quote_currency=quote,
            rate=rates[quote],
            requested_date=requested,
            observation_date=observation,
            provider=self.name,
            rate_type=self.rate_type,
            fetched_at=fetched,
        )

    def _request(self, path: str, params: dict[str, str] | None = None) -> Any:
        query = f"?{urlencode(params)}" if params else ""
        url = f"{self._base_url}{path}{query}"
        last_error: Exception | None = None
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            try:
                return self._once(url)
            except FxError as exc:
                if exc.code not in {"provider_unavailable", "provider_timeout"} or attempt + 1 >= attempts:
                    raise
                last_error = exc
                time.sleep(min(0.25 * (2**attempt), 2.0))
            except Exception as exc:
                last_error = exc
                raise
        raise FxError("provider_unavailable", "Frankfurter request failed after retries.") from last_error

    def _once(self, url: str) -> Any:
        request = Request(url, headers={"Accept": "application/json", "User-Agent": _USER_AGENT})
        try:
            if self._opener is not None:
                with self._opener(request, timeout=self._timeout) as response:
                    status = getattr(response, "status", 200)
                    raw = response.read()
            else:
                with urlopen(request, timeout=self._timeout) as response:
                    status = getattr(response, "status", 200)
                    raw = response.read()
        except TimeoutError as exc:
            raise FxError("provider_timeout", "Frankfurter request timed out.") from exc
        except HTTPError as exc:
            if exc.code in _RETRYABLE_STATUS:
                raise FxError("provider_unavailable", f"Frankfurter returned HTTP {exc.code}.") from exc
            if exc.code == 404:
                raise FxError("missing_rate", "Frankfurter has no observation for that request.") from exc
            raise FxError("invalid_provider_response", f"Frankfurter returned HTTP {exc.code}.") from exc
        except URLError as exc:
            reason = str(getattr(exc, "reason", exc))
            if "timed out" in reason.lower():
                raise FxError("provider_timeout", "Frankfurter request timed out.") from exc
            raise FxError("provider_unavailable", "Frankfurter could not be reached.") from exc
        if status in _RETRYABLE_STATUS:
            raise FxError("provider_unavailable", f"Frankfurter returned HTTP {status}.")
        if status >= 400:
            raise FxError("invalid_provider_response", f"Frankfurter returned HTTP {status}.")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FxError("invalid_provider_response", "Frankfurter response was not valid JSON.") from exc
        if not isinstance(payload, dict):
            raise FxError("invalid_provider_response", "Frankfurter response was not an object.")
        return payload


def _require_iso(value: str) -> str:
    code = normalize_currency(value)
    if code not in ISO_4217:
        raise FxError("unknown_currency", f"{value!r} is not a recognised ISO 4217 currency code.")
    return code


def _observation(payload: dict[str, Any]) -> tuple[date, datetime]:
    raw = payload.get("date")
    if not isinstance(raw, str):
        raise FxError("invalid_provider_response", "Frankfurter response omitted the observation date.")
    try:
        observation = date.fromisoformat(raw)
    except ValueError as exc:
        raise FxError("invalid_provider_response", "Frankfurter observation date was not ISO-8601.") from exc
    return observation, datetime.now(timezone.utc)


def _rates_map(payload: dict[str, Any]) -> dict[str, Decimal]:
    raw = payload.get("rates")
    if not isinstance(raw, dict) or not raw:
        raise FxError("invalid_provider_response", "Frankfurter response omitted rates.")
    found: dict[str, Decimal] = {}
    for key, value in raw.items():
        code = normalize_currency(str(key))
        if code not in ISO_4217:
            continue
        try:
            rate = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise FxError("invalid_provider_response", f"Frankfurter rate for {code} was not numeric.") from exc
        if rate <= 0:
            raise FxError("invalid_provider_response", f"Frankfurter rate for {code} was not a positive number.")
        found[code] = rate
    if not found:
        raise FxError("invalid_provider_response", "Frankfurter rates contained no recognised currencies.")
    return found
