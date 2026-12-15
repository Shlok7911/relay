"""Deterministic reading of grouped aggregation rows.

The SQL rows stay the source of truth. This does not recompute the aggregate
from raw records and does not ask a model to pick the maximum.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

_HIGH = re.compile(r"\b(highest|maximum|most|largest|greatest|top)\b", re.IGNORECASE)
_LOW = re.compile(r"\b(lowest|minimum|least|smallest)\b", re.IGNORECASE)
_METRIC = (
    (re.compile(r"\b(expenditure|expenditures|spent|spending|expenses|expense)\b", re.IGNORECASE), "expenditure"),
    (re.compile(r"\bpayments?\b", re.IGNORECASE), "payment total"),
    (re.compile(r"\binvoices?\b", re.IGNORECASE), "invoice total"),
)
_PREFERRED_KEYS = ("total", "sum", "amount", "expenditure", "value")


@dataclass(frozen=True)
class GroupedExtreme:
    """A highest or lowest group read from complete grouped rows."""

    sentence: str
    labels: tuple[str, ...]
    rendered: str | None
    tied: bool


def interpret_grouped_extreme(
    question: str,
    rows: Sequence[Mapping[str, object]],
    *,
    sources: Sequence[str] = (),
) -> str | None:
    """Name the winning group, or the tie, from grouped result rows.

    Returns None when the question is not asking for a highest or lowest group.
    """

    found = resolve_grouped_extreme(question, rows, sources=sources)
    if found is None:
        return None
    return found.sentence


def resolve_grouped_extreme(
    question: str,
    rows: Sequence[Mapping[str, object]],
    *,
    sources: Sequence[str] = (),
) -> GroupedExtreme | None:
    """Return every tied winning group. A missing numeric column returns None."""

    direction = _direction(question)
    if direction is None:
        return None
    metric = _metric_label(question)
    adjective = "highest" if direction == "max" else "lowest"
    citation = _citation(sources)
    if not rows:
        return GroupedExtreme(
            sentence=(
                f"No grouped results were returned, so the {adjective} {metric} cannot be identified.{citation}"
            ),
            labels=(),
            rendered=None,
            tied=False,
        )

    sample = rows[0]
    value_key = _value_key(sample, rows)
    if value_key is None:
        return None
    label_keys = [key for key in sample if key != value_key]
    if not label_keys:
        return None

    parsed: list[tuple[str, Decimal | None, object]] = []
    for row in rows:
        label = _label(row, label_keys)
        number = _number(row.get(value_key))
        parsed.append((label, number, row.get(value_key)))
    ranked = [(label, number, raw) for label, number, raw in parsed if number is not None]
    if not ranked:
        return GroupedExtreme(
            sentence=(
                f"The grouped results have no numeric {metric}, so the {adjective} value cannot be identified."
                f"{citation}"
            ),
            labels=(),
            rendered=None,
            tied=False,
        )

    target = max(number for _label, number, _raw in ranked) if direction == "max" else min(
        number for _label, number, _raw in ranked
    )
    winners = [(label, raw) for label, number, raw in ranked if number == target]
    rendered = _render(winners[0][1], target)
    names = tuple(label or "an unlabeled group" for label, _raw in winners)
    if len(names) == 1:
        sentence = f"{names[0]} had the {adjective} {metric} at {rendered}."
    else:
        sentence = f"{_join_names(names)} tied for the {adjective} {metric} at {rendered}."
    return GroupedExtreme(
        sentence=sentence + citation,
        labels=names,
        rendered=rendered,
        tied=len(names) > 1,
    )


def _direction(question: str) -> str | None:
    high = _HIGH.search(question) is not None
    low = _LOW.search(question) is not None
    if high and not low:
        return "max"
    if low and not high:
        return "min"
    return None


def _metric_label(question: str) -> str:
    for pattern, label in _METRIC:
        if pattern.search(question):
            return label
    return "value"


def _value_key(sample: Mapping[str, object], rows: Sequence[Mapping[str, object]]) -> str | None:
    numeric = [key for key in sample if any(_number(row.get(key)) is not None for row in rows)]
    pool = numeric or [
        key for key in sample if any(needle in key.lower() for needle in _PREFERRED_KEYS)
    ]
    if not pool:
        return None
    for needle in _PREFERRED_KEYS:
        for key in pool:
            if needle in key.lower():
                return key
    return pool[-1]


def _label(row: Mapping[str, object], keys: Sequence[str]) -> str:
    parts = []
    for key in keys:
        value = row.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text and text.lower() != "none":
            parts.append(text)
    return " ".join(parts)


def _number(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "")
    if not text or text.lower() in {"none", "null", "nan"}:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _render(raw: object, number: Decimal) -> str:
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _join_names(names: Sequence[str]) -> str:
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return ", ".join(names[:-1]) + f", and {names[-1]}"


def _citation(sources: Sequence[str]) -> str:
    labels = [item.strip() for item in sources if item and item.strip()]
    if not labels:
        return ""
    unique = list(dict.fromkeys(labels))
    return " Source: " + "; ".join(unique) + "."
