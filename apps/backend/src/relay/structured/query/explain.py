"""Explain a change from executed rows. No model arithmetic."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Mapping, Sequence

_QUARTER = re.compile(r"q\s*([1-4])", re.IGNORECASE)
_MONEY = Decimal("0.01")


def explain_quarter_change(rows: Sequence[Mapping[str, object]], quarter: int) -> str:
    """Compare one quarter with the previous quarter using values already returned."""

    if quarter < 1 or quarter > 4:
        return ""
    grouped: dict[tuple[int, str], Decimal] = {}
    for row in rows:
        number = _quarter(row.get("period_quarter"))
        if number is None:
            number = _quarter(row.get("period"))
        amount = _decimal(row.get("total_amount"))
        if number is None or amount is None:
            continue
        currency = str(row.get("currency_code") or row.get("currency") or "").strip().upper() or "unspecified"
        key = (number, currency)
        grouped[key] = grouped.get(key, Decimal("0")) + amount
    if not grouped:
        return (
            "The executed results do not include quarterly amounts, so the change was not calculated "
            "and no cause is stated."
        )
    currencies = {currency for _, currency in grouped}
    if len(currencies) > 1:
        parts = [
            sentence
            for currency in sorted(currencies)
            if (sentence := _paired_change(grouped, quarter, currency))
        ]
        if not parts:
            return (
                "The quarters are in more than one currency, so they were not subtracted. "
                "The figures do not establish a cause."
            )
        return (
            " ".join(parts)
            + " Amounts in different currencies were not subtracted. "
            "The change does not prove a cause."
        )
    currency = next(iter(currencies))
    current = grouped.get((quarter, currency))
    if current is None:
        return (
            f"Q{quarter} is not in the executed results, so the change was not calculated "
            "and no cause is stated."
        )
    previous_quarter = quarter - 1
    previous = grouped.get((previous_quarter, currency)) if previous_quarter >= 1 else None
    shown = _money(current)
    unit = "" if currency == "unspecified" else f" {currency}"
    if previous is None:
        return (
            f"Q{quarter} is {shown}{unit}. The previous quarter is not in these results, "
            "so no change was calculated. These figures do not establish a cause."
        )
    delta = (current - previous).quantize(_MONEY)
    direction = "higher" if delta > 0 else "lower" if delta < 0 else "unchanged"
    movement = _money(abs(delta))
    if delta == 0:
        change = f"Q{quarter} is unchanged from Q{previous_quarter} at {shown}{unit}."
    else:
        change = (
            f"Q{quarter} is {direction} than Q{previous_quarter} by {movement}{unit} "
            f"({_money(previous)}{unit} to {shown}{unit})."
        )
    return (
        f"{change} That difference is calculated from the executed quarterly totals. "
        "It describes the change and does not prove a cause. "
        "A department or vendor breakdown would show where it is concentrated, when those columns exist."
    )


def _paired_change(grouped: dict[tuple[int, str], Decimal], quarter: int, currency: str) -> str:
    """One currency's change. Empty when either quarter is missing, so unlike currencies are not crossed."""

    current = grouped.get((quarter, currency))
    previous_quarter = quarter - 1
    previous = grouped.get((previous_quarter, currency)) if previous_quarter >= 1 else None
    if current is None or previous is None:
        return ""
    delta = (current - previous).quantize(_MONEY)
    direction = "higher" if delta > 0 else "lower" if delta < 0 else "unchanged"
    unit = "" if currency == "unspecified" else f" {currency}"
    if delta == 0:
        return f"Q{quarter} {currency} is unchanged from Q{previous_quarter} at {_money(current)}{unit}."
    return (
        f"Q{quarter} {currency} is {direction} than Q{previous_quarter} by {_money(abs(delta))}{unit} "
        f"({_money(previous)}{unit} to {_money(current)}{unit})."
    )


def _quarter(value: object) -> int | None:
    if value is None:
        return None
    match = _QUARTER.search(str(value))
    if match:
        return int(match.group(1))
    text = str(value).strip()
    if text in {"1", "2", "3", "4"}:
        return int(text)
    return None


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


def _money(value: Decimal) -> str:
    return format(value.quantize(_MONEY), "f")
