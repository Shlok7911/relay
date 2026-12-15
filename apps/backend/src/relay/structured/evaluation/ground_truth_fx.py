"""Independent converted Northstar totals.

Rates come from the frozen Frankfurter EUR fixture. Arithmetic is Decimal.
This module does not import relay.fx.convert or the query pipeline.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from relay.structured.evaluation.ground_truth import SourceFact, _decimal, _in_year, _period_for, _rows, quantize_money

_FIXTURE = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "frankfurter_eur_2024_2026.json"
)
MAX_LOOKBACK_DAYS = 7
_ZERO = frozenset({"JPY", "KRW"})
_THREE = frozenset({"BHD", "KWD", "OMR"})


def load_frankfurter_fixture() -> dict[date, dict[str, Decimal]]:
    payload = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    found: dict[date, dict[str, Decimal]] = {}
    for raw_day, rates in payload["rates"].items():
        found[date.fromisoformat(raw_day)] = {code: Decimal(str(value)) for code, value in rates.items()}
        found[date.fromisoformat(raw_day)]["EUR"] = Decimal("1")
    return found


_RATES = load_frankfurter_fixture()


def _quantize(amount: Decimal, currency: str) -> Decimal:
    digits = 0 if currency in _ZERO else 3 if currency in _THREE else 2
    quantum = Decimal("1") if digits == 0 else Decimal("1").scaleb(-digits)
    return amount.quantize(quantum, rounding=ROUND_HALF_UP)


def observation_on_or_before(as_of: date) -> date | None:
    candidates = [day for day in _RATES if day <= as_of]
    if not candidates:
        return None
    chosen = max(candidates)
    if (as_of - chosen).days > MAX_LOOKBACK_DAYS:
        return None
    return chosen


def independent_rate(base: str, quote: str, as_of: date) -> Decimal | None:
    if base == quote:
        return Decimal("1")
    day = observation_on_or_before(as_of)
    if day is None:
        return None
    table = _RATES[day]
    if quote not in table or base not in table:
        return None
    return table[quote] / table[base]


def converted_transaction_facts(
    *,
    year: int | None = None,
    target: str,
    department: str | None = None,
    grain: str | None = None,
    by_department: bool = False,
) -> tuple[tuple[SourceFact, ...], tuple[SourceFact, ...]]:
    """Converted ledger totals plus excluded original amounts (typically QAR)."""

    converted: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal(0))
    excluded: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    for row in _rows("expense_transactions.csv"):
        if not _in_year(row["transaction_date"], year):
            continue
        if department is not None and row["department"].strip() != department:
            continue
        amount = _decimal(row["amount"])
        source = row["currency"].strip().upper()
        as_of = date.fromisoformat(row["transaction_date"].strip())
        rate = independent_rate(source, target, as_of)
        period = _period_for(row["transaction_date"], grain)
        group = row["department"].strip() if by_department else ""
        if rate is None:
            excluded[source] += amount
            continue
        converted[(period, group, target)] += amount * rate
    facts = tuple(
        SourceFact(period=period, group=group, currency=currency, amount=_quantize(amount, currency)).keyed()
        for (period, group, currency), amount in sorted(converted.items())
    )
    skipped = tuple(
        SourceFact(currency=code, amount=total).keyed() for code, total in sorted(excluded.items())
    )
    return facts, skipped


def converted_operating_facts(*, year: int, target: str) -> tuple[SourceFact, ...]:
    totals: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    for row in _rows("financial_quarterly_summary.csv"):
        if int(row["fiscal_year"]) != year:
            continue
        quarter = int(row["fiscal_quarter"].upper().replace("Q", ""))
        month = quarter * 3
        as_of = date(year, month, 28)
        from calendar import monthrange

        as_of = date(year, month, monthrange(year, month)[1])
        rate = independent_rate("USD", target, as_of)
        if rate is None:
            continue
        amount = _decimal(row["operating_expenses_usd"])
        totals[""] += amount * rate
    return tuple(
        SourceFact(currency=target, amount=_quantize(total, target)).keyed() for total in totals.values()
    )
