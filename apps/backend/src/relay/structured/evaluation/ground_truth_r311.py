"""Independent QAR-aware Northstar totals.

Frankfurter legs come from the frozen EUR fixture. QAR uses the frozen Qatar
Central Bank publication calendar and the published 3.64 buy rate. This module
does not import the production conversion service.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from relay.structured.evaluation.ground_truth import SourceFact, _decimal, _in_year, _period_for, _rows
from relay.structured.evaluation.ground_truth_fx import independent_rate

_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "qcb_usd_qar_publications.json"
_PAYLOAD = json.loads(_FIXTURE.read_text(encoding="utf-8"))
QCB_DATES = tuple(date.fromisoformat(day) for day in _PAYLOAD["publication_dates"])
QCB_QAR_PER_USD = Decimal(_PAYLOAD["qar_per_usd"])
QCB_USD_PER_QAR = Decimal(1) / QCB_QAR_PER_USD
MAX_LOOKBACK_DAYS = 7
_ZERO = frozenset({"JPY", "KRW"})
_THREE = frozenset({"BHD", "KWD", "OMR"})


def qcb_observation(as_of: date) -> date | None:
    earlier = [day for day in QCB_DATES if day <= as_of]
    if not earlier:
        return None
    chosen = earlier[-1]
    if (as_of - chosen).days > MAX_LOOKBACK_DAYS:
        return None
    return chosen


def coverage_rate(source: str, target: str, as_of: date) -> tuple[Decimal, str, date] | None:
    """Return rate, provider, and observation date. None means the row is excluded."""

    if source == target:
        return Decimal(1), "identity", as_of
    if source == "QAR" and target == "USD":
        observed = qcb_observation(as_of)
        if observed is None:
            return None
        return QCB_USD_PER_QAR, "qcb", observed
    if target == "QAR" and source == "USD":
        observed = qcb_observation(as_of)
        if observed is None:
            return None
        return QCB_QAR_PER_USD, "qcb", observed
    if "QAR" in {source, target}:
        return None
    rate = independent_rate(source, target, as_of)
    if rate is None:
        return None
    return rate, "frankfurter", as_of


def _quantize(amount: Decimal, currency: str) -> Decimal:
    digits = 0 if currency in _ZERO else 3 if currency in _THREE else 2
    quantum = Decimal("1") if digits == 0 else Decimal("1").scaleb(-digits)
    return amount.quantize(quantum, rounding=ROUND_HALF_UP)


def covered_transaction_facts(
    *,
    year: int | None = None,
    target: str,
    department: str | None = None,
    grain: str | None = None,
    by_department: bool = False,
) -> tuple[tuple[SourceFact, ...], dict[str, Decimal], dict[str, int]]:
    converted: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal(0))
    excluded: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    counts = {"source": 0, "converted": 0, "excluded": 0}
    for row in _rows("expense_transactions.csv"):
        if not _in_year(row["transaction_date"], year):
            continue
        if department is not None and row["department"].strip() != department:
            continue
        counts["source"] += 1
        amount = _decimal(row["amount"])
        source = row["currency"].strip().upper()
        as_of = date.fromisoformat(row["transaction_date"].strip())
        resolved = coverage_rate(source, target, as_of)
        period = _period_for(row["transaction_date"], grain)
        group = row["department"].strip() if by_department else ""
        if resolved is None:
            excluded[source] += amount
            counts["excluded"] += 1
            continue
        rate, _provider, _observed = resolved
        counts["converted"] += 1
        converted[(period, group, target)] += amount * rate
    facts = tuple(
        SourceFact(period=period, group=group, currency=currency, amount=_quantize(amount, currency)).keyed()
        for (period, group, currency), amount in sorted(converted.items())
    )
    return facts, dict(excluded), counts
