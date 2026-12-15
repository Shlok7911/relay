"""What a clarification is allowed to change.

The original question keeps its metric. The reply fills only the dimension the
assistant asked about.
"""

from __future__ import annotations

import re
from typing import Literal

from relay.assistant.schemas import AnalyticalIntent

ClarificationDimension = Literal[
    "dataset",
    "metric",
    "attribute",
    "grouping",
    "time_period",
    "entity",
    "filter",
]

_DATASET = re.compile(r"\b(?:which|what)\s+dataset\b|\bdataset should\b", re.IGNORECASE)
_METRIC = re.compile(
    r"\b(?:which|what)\s+(?:measure|metric|expenses|budget)\b|\bwhich one should i use\b",
    re.IGNORECASE,
)
_TIME = re.compile(r"\b(?:which|what)\s+(?:year|quarter|period|date)\b", re.IGNORECASE)
_GROUP = re.compile(r"\b(?:which|what)\s+(?:grouping|group)\b", re.IGNORECASE)
_ENTITY = re.compile(r"\b(?:which|who)\s+(?:person|department|vendor|one)\b", re.IGNORECASE)
_ATTRIBUTE = re.compile(
    r"\b(?:how many|number of|count of)\s+(?:different\s+|distinct\s+|unique\s+)?(.+?)(?:\s+are there|\s+do we have)?\s*\??$",
    re.IGNORECASE,
)
_SKIP = re.compile(
    r"^(?:employees?|people|staff|headcount|projects?)\b",
    re.IGNORECASE,
)
_YEAR = re.compile(r"^(?:19|20)\d{2}$")


def infer_analytical_intent(
    original: str,
    pending: str | None,
    options: tuple[str, ...] | list[str],
) -> AnalyticalIntent | None:
    """Record the open dimension and the metric the original question already named."""

    dimension = infer_dimension(original, pending, options)
    if dimension is None and not pending:
        return None
    attribute = _attribute_phrase(original)
    aggregation = "count_distinct" if attribute else None
    metric = "employee_count" if re.search(r"\b(?:employees?|people|staff|headcount)\b", original, re.IGNORECASE) else None
    if attribute and metric:
        metric = None
    groups = []
    if re.search(r"\b(?:each|every|by|per)\s+departments?\b", original, re.IGNORECASE):
        groups.append("department")
    if re.search(r"\b(?:each|every|by|per)\s+vendors?\b", original, re.IGNORECASE):
        groups.append("vendor")
    return AnalyticalIntent(
        clarification_dimension=dimension,
        attribute=attribute,
        aggregation=aggregation or ("count" if metric == "employee_count" else None),
        metric_id=metric,
        group_by=groups,
    )


def infer_dimension(
    original: str,
    pending: str | None,
    options: tuple[str, ...] | list[str],
) -> ClarificationDimension | None:
    blob = f"{original}\n{pending or ''}"
    if _DATASET.search(blob):
        return "dataset"
    if _TIME.search(blob) or any(_YEAR.fullmatch(item.strip()) for item in options):
        return "time_period"
    if _METRIC.search(blob):
        return "metric"
    if _GROUP.search(blob):
        return "grouping"
    if _ENTITY.search(blob):
        return "entity"
    if pending:
        return "filter"
    return None


def _attribute_phrase(original: str) -> str | None:
    match = _ATTRIBUTE.search(original.strip())
    if match is None:
        return None
    phrase = match.group(1).strip()
    if not phrase or _SKIP.search(phrase):
        return None
    return phrase
