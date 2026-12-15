"""Count a named attribute without replacing it with a different metric.

A clarification supplies one missing dimension, such as the dataset. It does not
change the attribute or the aggregation the original question asked for.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog

Action = Literal["answer", "clarify"]

_COUNT = re.compile(
    r"^(?:how many|number of|count of|count)\s+(?:different\s+|distinct\s+|unique\s+)?(?P<subject>.+?)\s*\??$",
    re.IGNORECASE,
)
_TRAILING = re.compile(
    r"\s+(?:are there|do we have|exist|are available)\s*$",
    re.IGNORECASE,
)
_SKIP_SUBJECT = re.compile(
    r"^(?:employees?|people|staff|headcount|projects?|invoices?|payments?|vendors?|"
    r"expenses?|expenditures?)\b",
    re.IGNORECASE,
)
_GROUPED = re.compile(r"\b(?:each|every|by|per)\b", re.IGNORECASE)


@dataclass(frozen=True)
class AttributeCount:
    action: Action
    phrase: str
    column_name: str
    column: CatalogColumn
    table: CatalogTable | None
    options: tuple[str, ...]
    message: str | None


def resolve_attribute_count(
    question: str,
    catalog: WorkspaceCatalog,
    choice: str | None = None,
) -> AttributeCount | None:
    """Match a distinct-attribute question to catalog columns. Return None to defer."""

    subject = _subject(question)
    if subject is None:
        return None
    matches = _matching_columns(catalog, subject)
    if not matches:
        return None
    column_name = matches[0][1].source_name
    phrase = _phrase(subject)
    selected = _select_table(matches, question, choice)
    if selected is None and len(matches) > 1:
        names = tuple(dict.fromkeys(table.dataset_name for table, _column in matches))
        return AttributeCount(
            action="clarify",
            phrase=phrase,
            column_name=column_name,
            column=matches[0][1],
            table=None,
            options=names,
            message=_clarify_message(phrase, matches),
        )
    if selected is None:
        return None
    table, column = selected
    return AttributeCount(
        action="answer",
        phrase=phrase,
        column_name=column.source_name,
        column=column,
        table=table,
        options=(),
        message=None,
    )


def _subject(question: str) -> str | None:
    match = _COUNT.match(question.strip())
    if match is None:
        return None
    subject = _TRAILING.sub("", match.group("subject").strip()).strip()
    if not subject or _SKIP_SUBJECT.search(subject) or _GROUPED.search(subject):
        return None
    return subject


def _phrase(subject: str) -> str:
    return " ".join(subject.split())


def _fold(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _forms(subject: str) -> set[str]:
    forms = {_fold(subject)}
    words = subject.split()
    if words and words[-1].lower().endswith("s") and len(words[-1]) > 3:
        singular = words[:-1] + [words[-1][:-1]]
        forms.add(_fold(" ".join(singular)))
    return {item for item in forms if len(item) >= 4}


def _matching_columns(
    catalog: WorkspaceCatalog,
    subject: str,
) -> list[tuple[CatalogTable, CatalogColumn]]:
    forms = _forms(subject)
    found: list[tuple[CatalogTable, CatalogColumn]] = []
    for table in catalog.tables:
        for column in table.columns:
            if _fold(column.source_name) in forms:
                found.append((table, column))
    return found


def _select_table(
    matches: list[tuple[CatalogTable, CatalogColumn]],
    question: str,
    choice: str | None,
) -> tuple[CatalogTable, CatalogColumn] | None:
    if len(matches) == 1 and not choice:
        return matches[0]
    haystack = f"{question}\n{choice or ''}".lower().replace("_", " ")
    chosen = [
        item
        for item in matches
        if item[0].dataset_name.lower() in f"{question}\n{choice or ''}".lower()
        or item[0].dataset_name.lower().replace("_", " ") in haystack
    ]
    if len(chosen) == 1:
        return chosen[0]
    if len(matches) == 1:
        return matches[0]
    return None


def _clarify_message(phrase: str, matches: list[tuple[CatalogTable, CatalogColumn]]) -> str:
    names = list(dict.fromkeys(table.dataset_name for table, _column in matches))
    column_names = list(dict.fromkeys(column.source_name for _table, column in matches))
    if len(names) == 2:
        listed = f"Both {names[0]} and {names[1]}"
    else:
        listed = ", ".join(names[:-1]) + f", and {names[-1]}"
    column = column_names[0] if len(column_names) == 1 else " or ".join(column_names)
    return (
        f"Which dataset should be used to count {phrase}? "
        f"{listed} contain a {column} column."
    )
