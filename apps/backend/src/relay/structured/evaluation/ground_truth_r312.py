"""Independent R3.12 amounts.

This module does not import the production converter. The Qatar figure is the
published buy rate of 3.64 QAR per USD, divided with Decimal and rounded
half-up to the US cent.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

QAR_PER_USD = Decimal("3.64")


def indicative_usd_for_qar(amount: str = "100000") -> Decimal:
    value = Decimal(amount) / QAR_PER_USD
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
