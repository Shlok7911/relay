"""Period alignment and variance rules for two financial series.

Rows come from already executed, validated queries. This module does not write
SQL, invent missing periods, fill gaps with zero, or convert currencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

_MONEY = Decimal("0.01")
_PERIOD = re.compile(
    r"(?P<year>19\d{2}|20\d{2})\s*[-/ ]?\s*Q\s*(?P<quarter>[1-4])",
    re.IGNORECASE,
)
_PERIOD_REVERSED = re.compile(
    r"Q\s*(?P<quarter>[1-4])\s*[-/ ]?\s*(?P<year>19\d{2}|20\d{2})",
    re.IGNORECASE,
)
_YEAR = re.compile(r"^(19\d{2}|20\d{2})$")

ComparisonMode = Literal["aligned", "side_by_side", "unavailable"]


@dataclass(frozen=True)
class AmountPoint:
    metric: str
    dataset: str
    period: str
    group: str
    currency: str | None
    amount: Decimal
    date_dimension: str


@dataclass(frozen=True)
class AlignedRow:
    period: str
    group: str
    left_metric: str
    left_dataset: str
    left_amount: Decimal | None
    left_currency: str | None
    left_date_dimension: str
    right_metric: str
    right_dataset: str
    right_amount: Decimal | None
    right_currency: str | None
    right_date_dimension: str
    comparable: bool
    variance: Decimal | None
    variance_percent: Decimal | None
    limitation: str


@dataclass(frozen=True)
class Alignment:
    mode: ComparisonMode
    comparable: bool
    variance_calculated: bool
    reason: str
    sign_convention: str | None
    rows: tuple[AlignedRow, ...]
    missing_periods: tuple[str, ...]
    unmatched_groups: tuple[str, ...]


def normalize_period(raw: str) -> str:
    """Map fiscal labels and SQL quarter buckets onto one period key."""

    text = (raw or "").strip()
    if not text:
        return ""
    match = _PERIOD.search(text)
    if match:
        return f"{match.group('year')}-Q{match.group('quarter')}"
    reversed_match = _PERIOD_REVERSED.search(text)
    if reversed_match:
        return f"{reversed_match.group('year')}-Q{reversed_match.group('quarter')}"
    year = _YEAR.fullmatch(text)
    if year:
        return year.group(1)
    return text


def money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(_MONEY, rounding=ROUND_HALF_UP), "f")


def align_series(
    left: list[AmountPoint] | tuple[AmountPoint, ...],
    right: list[AmountPoint] | tuple[AmountPoint, ...],
    *,
    definitions_compatible: bool,
    incompatibility_reason: str,
) -> Alignment:
    """Pair points that share a period and group. Never synthesize a missing amount."""

    left_points = list(left)
    right_points = list(right)
    left_dupes = _duplicate_keys(left_points)
    right_dupes = _duplicate_keys(right_points)
    left_fallback = left_points[0] if left_points else None
    right_fallback = right_points[0] if right_points else None
    slots = sorted({(point.period, point.group) for point in (*left_points, *right_points)})
    rows: list[AlignedRow] = []
    for period, group in slots:
        slot_left = [point for point in left_points if point.period == period and point.group == group]
        slot_right = [point for point in right_points if point.period == period and point.group == group]
        duplicate = any(key[:2] == (period, group) for key in left_dupes | right_dupes)
        for left_point, right_point in _pair(slot_left, slot_right):
            rows.append(
                _row(
                    left_point,
                    right_point,
                    duplicate=duplicate,
                    definitions_compatible=definitions_compatible,
                    incompatibility_reason=incompatibility_reason,
                    left_fallback=left_fallback,
                    right_fallback=right_fallback,
                )
            )
    missing = _one_sided_periods(left_points, right_points)
    unmatched = _one_sided_groups(left_points, right_points)
    variance_calculated = any(row.variance is not None for row in rows)
    shared_period = _shared(left_points, right_points, index=0)
    if not left_points or not right_points:
        mode: ComparisonMode = "unavailable"
    elif shared_period:
        mode = "aligned"
    else:
        mode = "side_by_side"
    comparable = bool(rows) and all(row.comparable for row in rows) and variance_calculated
    reason = _reason(
        mode=mode,
        definitions_compatible=definitions_compatible,
        incompatibility_reason=incompatibility_reason,
        variance_calculated=variance_calculated,
        missing=missing,
    )
    sign = "Variance = actual − baseline. Positive means actual is above the baseline." if variance_calculated else None
    return Alignment(
        mode=mode,
        comparable=comparable,
        variance_calculated=variance_calculated,
        reason=reason,
        sign_convention=sign,
        rows=tuple(rows),
        missing_periods=missing,
        unmatched_groups=unmatched,
    )


def render_alignment(alignment: Alignment, *, exceeded_requested: bool = False) -> str:
    """Explain the alignment in prose. Numbers are copied from aligned rows, not recomputed loosely."""

    parts: list[str] = []
    if exceeded_requested and not alignment.variance_calculated:
        parts.append("I can't determine which departments exceeded their budgets.")
    parts.append(alignment.reason)
    if alignment.sign_convention:
        parts.append(alignment.sign_convention)
    if alignment.rows:
        parts.append(_sample_lines(alignment.rows))
    if alignment.missing_periods:
        listed = ", ".join(alignment.missing_periods)
        parts.append(
            f"These periods appear on only one source and were not filled with zero: {listed}."
        )
    if alignment.unmatched_groups:
        listed = ", ".join(alignment.unmatched_groups)
        parts.append(f"These groups appear on only one source: {listed}.")
    if not alignment.variance_calculated:
        parts.append("No variance or variance percentage was calculated.")
    return " ".join(part.strip() for part in parts if part.strip())


def _pair(
    left_points: list[AmountPoint],
    right_points: list[AmountPoint],
) -> list[tuple[AmountPoint | None, AmountPoint | None]]:
    if not left_points:
        return [(None, point) for point in right_points]
    if not right_points:
        return [(point, None) for point in left_points]
    pairs: list[tuple[AmountPoint | None, AmountPoint | None]] = []
    used_left: set[int] = set()
    used_right: set[int] = set()
    for left_index, left_point in enumerate(left_points):
        for right_index, right_point in enumerate(right_points):
            if right_index in used_right or left_index in used_left:
                continue
            if left_point.currency and right_point.currency and left_point.currency == right_point.currency:
                pairs.append((left_point, right_point))
                used_left.add(left_index)
                used_right.add(right_index)
    leftover_left = [point for index, point in enumerate(left_points) if index not in used_left]
    leftover_right = [point for index, point in enumerate(right_points) if index not in used_right]
    if len(leftover_left) == 1 and leftover_right and leftover_left[0].currency is None:
        for point in leftover_right:
            pairs.append((leftover_left[0], point))
        return pairs
    if len(leftover_left) == 1 and len(leftover_right) == 1:
        pairs.append((leftover_left[0], leftover_right[0]))
        return pairs
    for point in leftover_left:
        pairs.append((point, None))
    for point in leftover_right:
        pairs.append((None, point))
    return pairs


def _row(
    left: AmountPoint | None,
    right: AmountPoint | None,
    *,
    duplicate: bool,
    definitions_compatible: bool,
    incompatibility_reason: str,
    left_fallback: AmountPoint | None,
    right_fallback: AmountPoint | None,
) -> AlignedRow:
    left_currency = left.currency if left is not None else None
    right_currency = right.currency if right is not None else None
    limitation = _limitation(
        left,
        right,
        duplicate=duplicate,
        definitions_compatible=definitions_compatible,
        incompatibility_reason=incompatibility_reason,
    )
    comparable = _comparable(
        left,
        right,
        duplicate=duplicate,
        definitions_compatible=definitions_compatible,
    )
    variance: Decimal | None = None
    percent: Decimal | None = None
    if comparable and left is not None and right is not None:
        variance = (right.amount - left.amount).quantize(_MONEY, rounding=ROUND_HALF_UP)
        if left.amount != 0:
            percent = ((right.amount - left.amount) / left.amount * Decimal(100)).quantize(
                _MONEY,
                rounding=ROUND_HALF_UP,
            )
        else:
            limitation = f"{limitation} The baseline is zero, so no percentage was calculated.".strip()
    return AlignedRow(
        period=(left or right).period if (left or right) is not None else "",
        group=(left or right).group if (left or right) is not None else "",
        left_metric=left.metric if left is not None else (left_fallback.metric if left_fallback is not None else ""),
        left_dataset=left.dataset if left is not None else (left_fallback.dataset if left_fallback is not None else ""),
        left_amount=left.amount if left is not None else None,
        left_currency=left_currency,
        left_date_dimension=left.date_dimension if left is not None else (left_fallback.date_dimension if left_fallback else ""),
        right_metric=right.metric if right is not None else (right_fallback.metric if right_fallback is not None else ""),
        right_dataset=right.dataset if right is not None else (right_fallback.dataset if right_fallback is not None else ""),
        right_amount=right.amount if right is not None else None,
        right_currency=right_currency,
        right_date_dimension=right.date_dimension if right is not None else (right_fallback.date_dimension if right_fallback else ""),
        comparable=comparable,
        variance=variance,
        variance_percent=percent,
        limitation=limitation,
    )


def _comparable(
    left: AmountPoint | None,
    right: AmountPoint | None,
    *,
    duplicate: bool,
    definitions_compatible: bool,
) -> bool:
    if duplicate or not definitions_compatible or left is None or right is None:
        return False
    if not left.currency or not right.currency:
        return False
    return left.currency == right.currency


def _limitation(
    left: AmountPoint | None,
    right: AmountPoint | None,
    *,
    duplicate: bool,
    definitions_compatible: bool,
    incompatibility_reason: str,
) -> str:
    if duplicate:
        return "Duplicate values exist for this period and group, so no variance was calculated."
    if left is None or right is None:
        return "One metric has no value for this period and currency. The gap was not filled with zero."
    if not definitions_compatible:
        return incompatibility_reason
    if not left.currency or not right.currency:
        return "A currency is not recorded, so the amounts are not a financial variance."
    if left.currency != right.currency:
        return f"{left.currency} and {right.currency} were not converted or subtracted."
    return ""


def _duplicate_keys(points: list[AmountPoint]) -> set[tuple[str, str, str]]:
    seen: set[tuple[str, str, str]] = set()
    duplicates: set[tuple[str, str, str]] = set()
    for point in points:
        key = (point.period, point.group, point.currency or "")
        if key in seen:
            duplicates.add(key)
        seen.add(key)
    return duplicates


def _one_sided_periods(left: list[AmountPoint], right: list[AmountPoint]) -> tuple[str, ...]:
    left_periods = {point.period for point in left if point.period}
    right_periods = {point.period for point in right if point.period}
    return tuple(sorted(left_periods.symmetric_difference(right_periods)))


def _one_sided_groups(left: list[AmountPoint], right: list[AmountPoint]) -> tuple[str, ...]:
    left_groups = {point.group for point in left if point.group}
    right_groups = {point.group for point in right if point.group}
    if not left_groups or not right_groups:
        return ()
    return tuple(sorted(left_groups.symmetric_difference(right_groups)))


def _shared(left: list[AmountPoint], right: list[AmountPoint], *, index: int) -> bool:
    left_values = {((point.period, point.group)[index]) for point in left}
    right_values = {((point.period, point.group)[index]) for point in right}
    return bool(left_values & right_values)


def _reason(
    *,
    mode: ComparisonMode,
    definitions_compatible: bool,
    incompatibility_reason: str,
    variance_calculated: bool,
    missing: tuple[str, ...],
) -> str:
    if mode == "unavailable":
        return "One side of the comparison has no recorded amount, so the figures were not treated as zero."
    if not definitions_compatible:
        return incompatibility_reason
    if mode == "side_by_side":
        return "The metrics do not share a reporting period. Both are shown, and no variance was calculated."
    if variance_calculated:
        text = "The paired amounts use the same metric relationship, period, and currency."
        if missing:
            text += " Periods that exist on only one source were left blank rather than zero."
        return text
    return "The periods can be shown together, but the amounts are not comparable."


def _sample_lines(rows: tuple[AlignedRow, ...]) -> str:
    lines: list[str] = []
    for row in rows[:12]:
        label = " ".join(part for part in (row.period, row.group) if part) or "total"
        left = _amount_text(row.left_amount, row.left_currency)
        right = _amount_text(row.right_amount, row.right_currency)
        lines.append(f"{label}: {row.left_metric} {left}; {row.right_metric} {right}.")
    extra = len(rows) - len(lines)
    if extra > 0:
        lines.append(f"{extra} more rows are in the table.")
    return " ".join(lines)


def _amount_text(amount: Decimal | None, currency: str | None) -> str:
    rendered = money(amount)
    if rendered is None:
        return "no amount in this currency"
    if currency:
        return f"{currency} {rendered}"
    return f"{rendered} (currency not recorded)"
