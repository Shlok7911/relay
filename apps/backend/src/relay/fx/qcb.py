"""Qatar Central Bank published buy rates.

The bank's Exchange Rates page reads a public SharePoint list. No API key is
used. ``RATE_AMOUT`` is Qatari riyal per one unit of the foreign currency (the
column the page labels Buy). The US dollar row is the standing peg; its own
timestamp stays on the peg date, so the observation date is the Asia/Qatar
calendar date of the other currencies inserted in the same batch.

JPY and CNH are omitted. The bank's page hides those rows because they have
not moved since 2021 and 2022. A missing pair is an error, not a substitute.
"""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from relay.fx.codes import ISO_4217, normalize_currency
from relay.fx.errors import FxError
from relay.fx.provider import RateQuote

DEFAULT_ITEMS_URL = "https://www.qcb.gov.qa/_api/web/lists/getbytitle('ExchangeRates')/items"
DOHA = ZoneInfo("Asia/Qatar")
PROVIDER_QCB = "qcb"
RATE_TYPE_BUY = "official_buy"
RATE_TYPE_CROSS = "official_buy_cross"
QCB_PUBLISHED = frozenset({"AUD", "CAD", "CHF", "EUR", "GBP", "HKD", "USD"})
QCB_STALE = frozenset({"JPY", "CNH", "CHN"})
QCB_SUPPORTED = QCB_PUBLISHED | {"QAR"}
_LABELS = {
    "AUD": "Australian dollar",
    "CAD": "Canadian dollar",
    "CHF": "Swiss franc",
    "EUR": "Euro",
    "GBP": "Pound sterling",
    "HKD": "Hong Kong dollar",
    "QAR": "Qatari riyal",
    "USD": "US dollar",
}
_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_USER_AGENT = "RelayFX/1.0"
_PAGE_CAP = 40


class QcbProvider:
    name = PROVIDER_QCB
    rate_type = RATE_TYPE_BUY

    def __init__(
        self,
        *,
        items_url: str = DEFAULT_ITEMS_URL,
        timeout_seconds: float = 20.0,
        max_retries: int = 2,
        opener=None,
    ) -> None:
        self._items_url = items_url
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._opener = opener
        self._calendar: dict[date, dict[str, Decimal]] | None = None

    def published_currencies(self) -> frozenset[str]:
        return QCB_PUBLISHED

    def get_supported_currencies(self) -> dict[str, str]:
        return {code: _LABELS[code] for code in sorted(QCB_SUPPORTED)}

    def get_rate(self, base_currency: str, quote_currency: str, rate_date: date) -> RateQuote:
        base = _require_iso(base_currency)
        quote = _require_iso(quote_currency)
        if base == quote:
            return _identity(base, rate_date)
        if not _pair_supported(base, quote):
            raise FxError(
                "unsupported_currency",
                f"Qatar Central Bank does not publish a {base}/{quote} rate.",
            )
        if rate_date > date.today():
            raise FxError("future_rate", "Qatar Central Bank rates are not requested for a future date.")
        table = self._calendar_for(rate_date)
        rate, rate_type = _pair_rate(base, quote, table)
        return _quote(base, quote, rate, rate_date, rate_date, rate_type)

    def get_latest_rate(self, base_currency: str, quote_currency: str) -> RateQuote:
        base = _require_iso(base_currency)
        quote = _require_iso(quote_currency)
        if not _pair_supported(base, quote):
            raise FxError(
                "unsupported_currency",
                f"Qatar Central Bank does not publish a {base}/{quote} rate.",
            )
        day, table = self._latest_table()
        rate, rate_type = _pair_rate(base, quote, table)
        return _quote(base, quote, rate, None, day, rate_type)

    def get_latest_rates(self, base_currency: str = "QAR") -> tuple[RateQuote, ...]:
        del base_currency
        day, table = self._latest_table()
        return tuple(
            _quote(code, "QAR", rate, None, day, RATE_TYPE_BUY) for code, rate in sorted(table.items()) if code != "QAR"
        )

    def observations_between(self, start: date, end: date) -> tuple[RateQuote, ...]:
        if end < start:
            raise FxError("rate_date_required", "The backfill end date is before the start date.")
        calendar = self._ensure_calendar()
        found: list[RateQuote] = []
        for day in sorted(calendar):
            if day < start or day > end:
                continue
            for code, rate in sorted(calendar[day].items()):
                found.append(_quote(code, "QAR", rate, day, day, RATE_TYPE_BUY))
        return tuple(found)

    def _latest_table(self) -> tuple[date, dict[str, Decimal]]:
        rows = self._items({"$select": _SELECT, "$orderby": "ID desc", "$top": "40"})
        calendar = _calendar_from_rows(rows)
        if not calendar:
            raise FxError("invalid_provider_response", "Qatar Central Bank did not return a publication batch.")
        day = max(calendar)
        if day > date.today():
            raise FxError("future_rate", "Qatar Central Bank returned an observation after today.")
        return day, calendar[day]

    def _calendar_for(self, rate_date: date) -> dict[str, Decimal]:
        calendar = self._ensure_calendar()
        table = calendar.get(rate_date)
        if table is None:
            raise FxError(
                "missing_rate",
                f"Qatar Central Bank has no publication on {rate_date.isoformat()}.",
            )
        return table

    def _ensure_calendar(self) -> dict[date, dict[str, Decimal]]:
        if self._calendar is None:
            self._calendar = _calendar_from_rows(self._paged())
            if not self._calendar:
                raise FxError("invalid_provider_response", "Qatar Central Bank history was empty.")
        return self._calendar

    def _paged(self) -> list[dict[str, Any]]:
        url = self._collection_url({"$select": _SELECT, "$orderby": "ID asc", "$top": "500"})
        rows: list[dict[str, Any]] = []
        pages = 0
        while url:
            pages += 1
            if pages > _PAGE_CAP:
                raise FxError("invalid_provider_response", "Qatar Central Bank history exceeded the page limit.")
            payload = self._get_json(url)
            results = _results(payload)
            rows.extend(results)
            nxt = payload.get("d", {}).get("__next") if isinstance(payload.get("d"), dict) else None
            url = str(nxt) if isinstance(nxt, str) and nxt else None
            if url:
                _require_same_host(url, self._items_url)
        return rows

    def _items(self, params: dict[str, str]) -> list[dict[str, Any]]:
        return _results(self._get_json(self._collection_url(params)))

    def _collection_url(self, params: dict[str, str]) -> str:
        parts = []
        for key, value in params.items():
            parts.append(quote(key, safe="$") + "=" + quote(value, safe=""))
        joiner = "&" if "?" in self._items_url else "?"
        return self._items_url + joiner + "&".join(parts)

    def _get_json(self, url: str) -> dict[str, Any]:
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
        raise FxError("provider_unavailable", "Qatar Central Bank request failed after retries.") from last_error

    def _once(self, url: str) -> dict[str, Any]:
        request = Request(url, headers={"Accept": "application/json;odata=verbose", "User-Agent": _USER_AGENT})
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
            raise FxError("provider_timeout", "Qatar Central Bank request timed out.") from exc
        except HTTPError as exc:
            if exc.code in _RETRYABLE_STATUS:
                raise FxError("provider_unavailable", f"Qatar Central Bank returned HTTP {exc.code}.") from exc
            raise FxError("invalid_provider_response", f"Qatar Central Bank returned HTTP {exc.code}.") from exc
        except URLError as exc:
            reason = str(getattr(exc, "reason", exc))
            if "timed out" in reason.lower():
                raise FxError("provider_timeout", "Qatar Central Bank request timed out.") from exc
            raise FxError("provider_unavailable", "Qatar Central Bank could not be reached.") from exc
        if status in _RETRYABLE_STATUS:
            raise FxError("provider_unavailable", f"Qatar Central Bank returned HTTP {status}.")
        if status >= 400:
            raise FxError("invalid_provider_response", f"Qatar Central Bank returned HTTP {status}.")
        if raw.lstrip().startswith(b"<") or raw.lstrip().startswith(b"\r\n<"):
            raise FxError("invalid_provider_response", "Qatar Central Bank response was not JSON.")
        try:
            payload = json.loads(raw.decode("utf-8"), parse_float=Decimal, parse_int=Decimal)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FxError("invalid_provider_response", "Qatar Central Bank response was not valid JSON.") from exc
        if not isinstance(payload, dict):
            raise FxError("invalid_provider_response", "Qatar Central Bank response was not an object.")
        return payload


_SELECT = "ID,CURR_CODE,RATE_AMOUT,RATE_DATETIME"


def _calendar_from_rows(rows: list[dict[str, Any]]) -> dict[date, dict[str, Decimal]]:
    moving: dict[date, list[tuple[int, str, Decimal]]] = {}
    usd: list[tuple[int, Decimal]] = []
    for row in rows:
        code = normalize_currency(str(row.get("CURR_CODE", "")))
        if code in QCB_STALE or code not in QCB_PUBLISHED:
            continue
        amount = _amount(row.get("RATE_AMOUT"), code)
        row_id = int(row.get("ID"))
        if code == "USD":
            usd.append((row_id, amount))
            continue
        observed = _doha_date(row.get("RATE_DATETIME"))
        moving.setdefault(observed, []).append((row_id, code, amount))
    calendar: dict[date, dict[str, Decimal]] = {}
    for observed, group in moving.items():
        anchor = max(item[0] for item in group)
        rates: dict[str, Decimal] = {}
        for row_id, code, amount in sorted(group):
            rates[code] = amount
        nearest: tuple[int, Decimal] | None = None
        for row_id, amount in usd:
            if abs(row_id - anchor) <= 12 and (nearest is None or row_id > nearest[0]):
                nearest = (row_id, amount)
        if nearest is not None:
            rates["USD"] = nearest[1]
        calendar[observed] = rates
    return calendar


def _pair_supported(base: str, quote: str) -> bool:
    return base in QCB_SUPPORTED and quote in QCB_SUPPORTED and base != quote


def _pair_rate(base: str, quote: str, table: dict[str, Decimal]) -> tuple[Decimal, str]:
    """Return quote units per one base unit from one publication table."""

    if base in table and quote == "QAR":
        return table[base], RATE_TYPE_BUY
    if quote in table and base == "QAR":
        return Decimal("1") / table[quote], RATE_TYPE_BUY
    if base in table and quote in table:
        return table[base] / table[quote], RATE_TYPE_CROSS
    raise FxError(
        "missing_rate",
        f"Qatar Central Bank published no {base}/{quote} rate in that batch.",
    )


def _results(payload: dict[str, Any]) -> list[dict[str, Any]]:
    body = payload.get("d")
    if not isinstance(body, dict):
        raise FxError("invalid_provider_response", "Qatar Central Bank response omitted the list payload.")
    results = body.get("results")
    if not isinstance(results, list):
        raise FxError("invalid_provider_response", "Qatar Central Bank response omitted list rows.")
    return [row for row in results if isinstance(row, dict)]


def _amount(value: Any, code: str) -> Decimal:
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise FxError("invalid_provider_response", f"Qatar Central Bank rate for {code} was not numeric.") from exc
    if amount <= 0:
        raise FxError("invalid_provider_response", f"Qatar Central Bank rate for {code} was not a positive number.")
    return amount


def _doha_date(value: Any) -> date:
    if not isinstance(value, str) or not value:
        raise FxError("invalid_provider_response", "Qatar Central Bank omitted the rate timestamp.")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise FxError("invalid_provider_response", "Qatar Central Bank rate timestamp was not ISO-8601.") from exc
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(DOHA).date()


def _require_same_host(url: str, origin: str) -> None:
    if urlparse(url).netloc != urlparse(origin).netloc:
        raise FxError("invalid_provider_response", "Qatar Central Bank returned a next page on another host.")


def _require_iso(value: str) -> str:
    code = normalize_currency(value)
    if code not in ISO_4217:
        raise FxError("unknown_currency", f"{value!r} is not a recognised ISO 4217 currency code.")
    return code


def _identity(code: str, rate_date: date) -> RateQuote:
    return _quote(code, code, Decimal("1"), rate_date, rate_date, "identity")


def _quote(
    base: str,
    quote: str,
    rate: Decimal,
    requested: date | None,
    observed: date,
    rate_type: str,
) -> RateQuote:
    return RateQuote(
        base_currency=base,
        quote_currency=quote,
        rate=rate,
        requested_date=requested,
        observation_date=observed,
        provider=PROVIDER_QCB,
        rate_type=rate_type,
        fetched_at=datetime.now(timezone.utc),
    )
