"""Deterministic comparison of expected facts and executed rows.

Monetary values are quantized to cents with half-up rounding. Counts must match
exactly. This module does not import the query planner or compiler.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from relay.structured.evaluation.ground_truth import MONEY, SourceFact, quantize_money

_QUARTER = re.compile(
    r"(?P<year>19\d{2}|20\d{2})\s*[-/ ]?\s*Q\s*(?P<quarter>[1-4])",
    re.IGNORECASE,
)
_QUARTER_REVERSED = re.compile(
    r"Q\s*(?P<quarter>[1-4])\s*[-/ ]?\s*(?P<year>19\d{2}|20\d{2})",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FactDelta:
    kind: str
    expected: str
    actual: str


def canon_period(raw: object) -> str:
    text = "" if raw is None else str(raw).strip()
    if not text:
        return ""
    match = _QUARTER.search(text)
    if match:
        return f"{match.group('year')}-Q{match.group('quarter')}"
    reversed_match = _QUARTER_REVERSED.search(text)
    if reversed_match:
        return f"{reversed_match.group('year')}-Q{reversed_match.group('quarter')}"
    if re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", text):
        return text
    return text


def canon_currency(raw: object) -> str:
    text = "" if raw is None else str(raw).strip()
    if not text or text.lower() in {"not recorded", "none", "null", "n/a"}:
        return ""
    return text.upper()


def parse_amount(raw: object) -> Decimal | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, Decimal):
        return quantize_money(raw)
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return quantize_money(Decimal(raw))
    if isinstance(raw, float):
        return quantize_money(Decimal(str(raw)))
    text = str(raw).strip().replace(",", "")
    if not text or text.lower() in {"none", "null", "n/a"}:
        return None
    return quantize_money(Decimal(text))


def parse_count(raw: object) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    text = str(raw).strip().replace(",", "")
    if not text:
        return None
    number = Decimal(text)
    if number != number.to_integral_value():
        return None
    return int(number)


def fact_key(fact: SourceFact) -> tuple[str, str, str, str]:
    keyed = fact.keyed()
    return (keyed.side, canon_period(keyed.period), keyed.group, canon_currency(keyed.currency))


def collapse(facts: tuple[SourceFact, ...] | list[SourceFact]) -> dict[tuple[str, str, str, str], SourceFact]:
    """Reject two different amounts or counts for the same group."""

    found: dict[tuple[str, str, str, str], SourceFact] = {}
    for fact in facts:
        keyed = fact.keyed()
        key = fact_key(keyed)
        previous = found.get(key)
        if previous is None:
            found[key] = keyed
            continue
        if previous.amount != keyed.amount or previous.count != keyed.count:
            raise ValueError(f"Duplicate group {key} has conflicting values.")
    return found


def compare_facts(
    expected: tuple[SourceFact, ...] | list[SourceFact],
    actual: tuple[SourceFact, ...] | list[SourceFact],
) -> list[FactDelta]:
    left = collapse(expected)
    right = collapse(actual)
    deltas: list[FactDelta] = []
    for key in sorted(set(left) | set(right)):
        exp = left.get(key)
        got = right.get(key)
        label = _label(key)
        if exp is None or got is None:
            deltas.append(
                FactDelta(
                    "missing_group" if got is None else "extra_group",
                    _render(exp) if exp is not None else "absent",
                    _render(got) if got is not None else "absent",
                )
            )
            continue
        if exp.count is not None or got.count is not None:
            if exp.count != got.count:
                deltas.append(FactDelta("count", f"{label} count {exp.count}", f"{label} count {got.count}"))
        if exp.amount is not None or got.amount is not None:
            if exp.amount != got.amount:
                deltas.append(FactDelta("amount", f"{label} {exp.amount}", f"{label} {got.amount}"))
    return deltas


def compare_amount_multiset(
    expected: tuple[SourceFact, ...],
    actual: tuple[SourceFact, ...],
) -> list[FactDelta]:
    """Row listings may repeat an amount. Order does not matter."""

    left: Counter[tuple[str, str]] = Counter(
        (fact.keyed().currency, str(fact.keyed().amount)) for fact in expected if fact.amount is not None
    )
    right: Counter[tuple[str, str]] = Counter(
        (fact.keyed().currency, str(fact.keyed().amount)) for fact in actual if fact.amount is not None
    )
    deltas: list[FactDelta] = []
    for key in sorted(set(left) | set(right)):
        if left[key] != right[key]:
            deltas.append(
                FactDelta(
                    "row_multiset",
                    f"{key[0]} {key[1]} x{left[key]}",
                    f"{key[0]} {key[1]} x{right[key]}",
                )
            )
    return deltas


def money_tokens(text: str) -> list[Decimal]:
    """Decimal amounts written in an answer. Four-digit years are not amounts."""

    found: list[Decimal] = []
    for match in re.finditer(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+\.\d+", text or ""):
        token = match.group(0).replace(",", "")
        number = Decimal(token).quantize(MONEY, rounding=ROUND_HALF_UP)
        found.append(number)
    return found


def combined_currency_total(facts: tuple[SourceFact, ...]) -> Decimal | None:
    """Sum across currencies. Callers use this only to detect an illegal combined total."""

    amounts = [fact.keyed().amount for fact in facts if fact.side == "value" and fact.amount is not None]
    currencies = {fact.keyed().currency for fact in facts if fact.side == "value" and fact.amount is not None}
    if len(currencies) < 2 or not amounts:
        return None
    total = quantize_money(sum(amounts, Decimal(0)))
    if any(fact.keyed().amount == total for fact in facts if fact.amount is not None):
        return None
    return total


def _label(key: tuple[str, str, str, str]) -> str:
    side, period, group, currency = key
    bits = [bit for bit in (side if side != "value" else "", period, group, currency) if bit]
    return " ".join(bits) or "total"


def _render(fact: SourceFact | None) -> str:
    if fact is None:
        return "absent"
    if fact.count is not None:
        return f"{_label(fact_key(fact))} count {fact.count}"
    return f"{_label(fact_key(fact))} {fact.amount}"
