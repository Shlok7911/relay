"""Read citation fields that extraction actually produced.

Missing page or section stays missing. A heading is never guessed from the
chunk text, and a page number is never guessed from a character offset.
Version and effective date are read only from explicit ``Version:`` and
``Effective date:`` lines, never from a passing mention in a sentence.
"""

import re

_VERSION_LINE = re.compile(r"(?im)^\s*version:\s*([0-9]+(?:\.[0-9]+)*)\s*$")
_EFFECTIVE_LINE = re.compile(r"(?im)^\s*effective date:\s*(\d{4}-\d{2}-\d{2})\s*$")
_VERSION_VALUE = re.compile(r"^[0-9]+(?:\.[0-9]+)*$")
_DATE_VALUE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def labels_from_text(text: str) -> tuple[str | None, str | None]:
    version = _VERSION_LINE.search(text)
    effective = _EFFECTIVE_LINE.search(text)
    return (
        version.group(1) if version is not None else None,
        effective.group(1) if effective is not None else None,
    )


def page_number(metadata: object) -> int | None:
    if not isinstance(metadata, dict):
        return None
    page = metadata.get("page")
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        return None
    return page


def section_name(metadata: object) -> str | None:
    if not isinstance(metadata, dict):
        return None
    section = metadata.get("section")
    if not isinstance(section, str):
        return None
    cleaned = section.strip()
    return cleaned or None


def document_version(metadata: object) -> str | None:
    return _metadata_match(metadata, "version", _VERSION_VALUE)


def effective_date(metadata: object) -> str | None:
    return _metadata_match(metadata, "effective_date", _DATE_VALUE)


def _metadata_match(metadata: object, key: str, pattern: re.Pattern[str]) -> str | None:
    if not isinstance(metadata, dict):
        return None
    value = metadata.get(key)
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if pattern.fullmatch(cleaned) is None:
        return None
    return cleaned
