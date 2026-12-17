"""State a population difference without explaining a cause the sources do not give."""

from __future__ import annotations

import re

from relay.assistant.schemas import EvidencePack

_HEADCOUNT = re.compile(
    r"^(?:what(?:'s| is) (?:our|the) (?:total |company )?headcount\b|"
    r"how many (?:people|employees|staff) (?:do we (?:employ|have)|are there|does the company employ))\b",
    re.IGNORECASE,
)
_WORKFORCE = re.compile(
    r"(?P<sentence>[^.\n]{0,180}\b(?P<count>\d[\d,]*)\s+(?:people|employees|staff)\b[^.\n]{0,80})",
    re.IGNORECASE,
)
_EMPLOYS = re.compile(
    r"(?P<sentence>[^.\n]{0,160}\b(?:employs|employing|employed|workforce of|headcount of)\s+(?P<count>\d[\d,]*)\b[^.\n]{0,80})",
    re.IGNORECASE,
)


_DEPT_ROW = re.compile(
    r"\|\s*(?P<name>[A-Za-z][^|\n]{1,40}?)\s*\|(?:[^|\n]*\|){1,6}\s*(?P<count>\d{2,6})\s*\|"
)


def workforce_document_query(question: str) -> str | None:
    """A second retrieval query so a planning-baseline sentence can be found."""

    opening = question.split("\n", 1)[0]
    if _HEADCOUNT.search(opening) is None:
        return None
    return "planning baseline employs people"


def population_discrepancy(pack: EvidencePack) -> str | None:
    """Both figures, with the source's own wording. No invented reason."""

    if _HEADCOUNT.search(pack.question) is None:
        return None
    if re.search(r"\b(?:by|per|each|every)\s+departments?\b", pack.question, re.IGNORECASE):
        return None
    counted = _structured_count(pack)
    if counted is None:
        return None
    documented = _documented_workforce(pack)
    dataset = _dataset_name(pack)
    if documented is not None and counted != documented[0]:
        number, filename, qualifier = documented
        return (
            f"The {dataset} contains {counted:,} distinct employee records. "
            f"{filename} states {qualifier} {number:,}. "
            "The available sources do not establish why these figures differ, so I cannot confirm a single current company-wide headcount."
        )
    listed = _listed_department_headcounts(pack)
    if listed is None:
        return None
    filename, figures = listed
    return (
        f"The {dataset} contains {counted:,} distinct employee records. "
        f"{filename} lists department headcount figures, including {figures}. "
        "The available sources do not establish whether those figures describe the same population or the same date, "
        "so I cannot confirm a single current company-wide headcount."
    )


def _structured_count(pack: EvidencePack) -> int | None:
    structured = pack.structured
    if structured is None or structured.status != "answered":
        return None
    for item in structured.aggregations:
        if item.value is None:
            continue
        label = f"{item.function} {item.label} {item.column_name or ''}".lower()
        if item.function == "count" or "count" in label:
            try:
                return int(item.value)
            except (TypeError, ValueError):
                continue
    return None


def _dataset_name(pack: EvidencePack) -> str:
    structured = pack.structured
    if structured is not None and structured.sources:
        return structured.sources[0].dataset_name.replace("_", " ")
    return "employee records"


def _documented_workforce(pack: EvidencePack) -> tuple[int, str, str] | None:
    documents = pack.documents
    if documents is None:
        return None
    fallback: tuple[int, str, str] | None = None
    for item in documents.items:
        excerpt = item.excerpt.strip()
        if not excerpt or not _census_document(item.filename, excerpt):
            continue
        found = _EMPLOYS.search(excerpt) or _WORKFORCE.search(excerpt)
        if found is None:
            continue
        number = int(found.group("count").replace(",", ""))
        sentence = " ".join(found.group("sentence").split())
        qualifier = "a planning baseline of" if "planning baseline" in sentence.lower() else "a figure of"
        chosen = (number, item.filename, qualifier)
        if "planning baseline" in sentence.lower():
            return chosen
        if fallback is None:
            fallback = chosen
    return fallback


def _listed_department_headcounts(pack: EvidencePack) -> tuple[str, str] | None:
    documents = pack.documents
    if documents is None:
        return None
    for item in documents.items:
        if not _census_document(item.filename, item.excerpt):
            continue
        listed = _department_headcounts(item.excerpt)
        if len(listed) < 3:
            continue
        shown = ", ".join(f"{name} {count:,}" for name, count in listed[:6])
        return item.filename, shown
    return None


def _census_document(filename: str, excerpt: str) -> bool:
    """Policy and handbook files are rules, not a current workforce census."""

    name = filename.lower()
    if any(token in name for token in ("policy", "handbook", "sop", "procedure")):
        lowered = excerpt.lower()
        return "headcount" in lowered or "planning baseline" in lowered
    return True


def _department_headcounts(excerpt: str) -> list[tuple[str, int]]:
    if "headcount" not in excerpt.lower():
        return []
    rows: list[tuple[str, int]] = []
    seen: set[str] = set()
    for match in _DEPT_ROW.finditer(excerpt):
        name = " ".join(match.group("name").split())
        if name.lower() in {"department", "head", "business unit"} or name.lower() in seen:
            continue
        seen.add(name.lower())
        rows.append((name, int(match.group("count"))))
    return rows
